# /// script
# requires-python = ">=3.9"
# dependencies = ["edge-tts>=7.0"]
# ///
"""edge-voiceover: free neural voiceover for any video, with word-level timing.

Commands
  voices  list the available voices (filter with --lang)
  make    script (.txt or .json) -> voice.wav + timeline.json + captions.srt
  mux     put voice.wav on a video: duck or mute the original audio, add music,
          soft or burned-in subtitles, loudness -14 LUFS

Voices come from Microsoft Edge's online read-aloud service through the
edge-tts library: no API key, no account, internet required.
Requires ffmpeg and ffprobe on PATH.
"""

import argparse
import array
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave

SR = 48000
DEFAULT_POOLS = {
    "it": ["it-IT-IsabellaNeural", "it-IT-DiegoNeural"],
    "en": ["en-US-AriaNeural", "en-US-ChristopherNeural", "en-US-JennyNeural", "en-US-GuyNeural"],
    "es": ["es-ES-ElviraNeural", "es-ES-AlvaroNeural"],
    "fr": ["fr-FR-YvetteNeural", "fr-FR-YvesNeural"],
    "de": ["de-DE-TanjaNeural", "de-DE-ChristophNeural"],
    "pt": ["pt-BR-FranciscaNeural", "pt-BR-AntonioNeural"],
}

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except Exception:
        pass


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def need(tool):
    if not shutil.which(tool):
        die(f"{tool} not found on PATH. Install ffmpeg (it ships ffprobe too).")


def import_edge_tts():
    try:
        import edge_tts  # noqa: F401
        return edge_tts
    except ImportError:
        die("edge-tts is not installed. Run this script with `uv run voiceover.py ...` "
            "or `pip install edge-tts` in a virtual environment.")


# ------------------------------------------------------------------ script parsing

def parse_voice_spec(spec):
    """'it-IT-DiegoNeural,rate=+5%,pitch=-2Hz' -> dict"""
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    cfg = {"voice": parts[0]}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        if k in ("rate", "pitch", "volume"):
            cfg[k] = v
        else:
            die(f"unknown voice option '{k}' (use rate, pitch, volume)")
    return cfg


def load_script(path):
    """Return (voices, lines). Each line: {id, who, text, gap?, at?, pause_before}."""
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    if path.lower().endswith(".json"):
        data = json.loads(raw)
        if isinstance(data, list):
            data = {"lines": data}
        voices = {}
        for who, v in (data.get("voices") or {}).items():
            voices[who] = parse_voice_spec(v) if isinstance(v, str) else dict(v)
        lines = []
        for i, ln in enumerate(data.get("lines", [])):
            if not str(ln.get("text", "")).strip():
                continue
            lines.append({
                "id": ln.get("id") or f"l{i + 1:02d}",
                "who": ln.get("who", "narrator"),
                "text": ln["text"].strip(),
                "gap": ln.get("gap"),
                "at": ln.get("at"),
                "pause_before": float(ln.get("pause_before", 0)),
            })
        return voices, lines

    voices, lines = {}, []
    pending_pause, pending_at = 0.0, None
    who_re = re.compile(r"^([^\s:\[\]][^:\[\]]{0,30}):\s+(.+)$")
    for n, row in enumerate(raw.splitlines(), 1):
        s = row.strip()
        if not s or s.startswith("#"):
            continue
        m = re.fullmatch(r"\[(pause|pausa)\s+([\d.]+)\s*s?\]", s, re.I)
        if m:
            pending_pause += float(m.group(2))
            continue
        m = re.fullmatch(r"\[at\s+([\d.:]+)\s*s?\]", s, re.I)
        if m:
            v = m.group(1)
            pending_at = sum(float(x) * 60 ** i for i, x in enumerate(reversed(v.split(":"))))
            continue
        m = re.fullmatch(r"\[voice\s+([^=\]]+?)\s*=\s*([^\]]+)\]", s, re.I)
        if m:
            voices[m.group(1).strip()] = parse_voice_spec(m.group(2))
            continue
        m = who_re.match(s)
        who, text = (m.group(1).strip(), m.group(2).strip()) if m else ("narrator", s)
        lines.append({"id": f"l{len(lines) + 1:02d}", "who": who, "text": text, "gap": None,
                      "at": pending_at, "pause_before": pending_pause})
        pending_pause, pending_at = 0.0, None
    return voices, lines


def assign_voices(voices, lines, cli_voices, lang):
    for spec in cli_voices or []:
        who, _, v = spec.partition("=")
        if not v:
            die(f"--voice expects NAME=VOICE, got '{spec}'")
        voices[who.strip()] = parse_voice_spec(v)
    pool = [v for v in DEFAULT_POOLS.get(lang, []) if v not in {c["voice"] for c in voices.values()}]
    for ln in lines:
        if ln["who"] not in voices:
            if not pool:
                die(f"no voice for speaker '{ln['who']}': pass --voice \"{ln['who']}=<voice>\" "
                    f"(list voices with: voiceover.py voices --lang {lang})")
            voices[ln["who"]] = {"voice": pool.pop(0)}
    return voices


# ------------------------------------------------------------------ audio helpers

def ffprobe_duration(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                   "-of", "default=nw=1:nk=1", path], text=True).strip()
    return float(out)


def has_audio(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a",
                                   "-show_entries", "stream=index", "-of", "csv=p=0", path], text=True)
    return bool(out.strip())


def read_wav(path):
    with wave.open(path, "rb") as w:
        assert w.getnchannels() == 2 and w.getsampwidth() == 2
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
    return a


def write_wav(path, samples):
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(samples.tobytes())


def trim(samples, thresh=130, keep=0.06):
    """Trim leading/trailing silence. Returns (samples, seconds trimmed at start)."""
    n = len(samples) // 2
    first, last = None, None
    for i in range(n):
        if abs(samples[2 * i]) > thresh or abs(samples[2 * i + 1]) > thresh:
            first = i
            break
    if first is None:
        return samples, 0.0
    for i in range(n - 1, -1, -1):
        if abs(samples[2 * i]) > thresh or abs(samples[2 * i + 1]) > thresh:
            last = i
            break
    pad = int(keep * SR)
    a, b = max(0, first - pad), min(n, last + pad)
    return samples[2 * a:2 * b], a / SR


async def synth_line(edge_tts, text, cfg, mp3):
    kw = {k: cfg[k] for k in ("rate", "pitch", "volume") if k in cfg}
    com = edge_tts.Communicate(text, voice=cfg["voice"], boundary="WordBoundary", **kw)
    words = []
    with open(mp3, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                s = ch["offset"] / 1e7
                words.append({"w": ch["text"], "s": s, "e": s + ch["duration"] / 1e7})
    return words


# ------------------------------------------------------------------ captions

def caption_cues(line, max_chars):
    text, words = line["text"], line["words"]
    if not words:
        return [{"start": line["start"], "end": line["end"], "text": text}]
    low, pos, p = text.lower(), [], 0
    for w in words:
        i = low.find(w["w"].lower(), p)
        pos.append(i if i >= 0 else p)
        if i >= 0:
            p = i + len(w["w"])
    cues, s = [], 0
    for i in range(len(words)):
        end_pos = pos[i + 1] if i + 1 < len(words) else len(text)
        piece = text[pos[s]:end_pos].strip()
        nxt = text[pos[s]:(pos[i + 2] if i + 2 < len(words) else len(text))].strip()
        stop = re.search(r"[.!?:;]$", piece) or (re.search(r"[,…]$", piece) and len(piece) > max_chars * 0.5)
        rest = text[end_pos:].strip()
        if i < len(words) - 1 and len(rest) <= 12 and len(piece) + len(rest) <= max_chars + 14 and not stop:
            continue  # keep a short tail ("minuti.") with its cue instead of orphaning it
        if i == len(words) - 1 or stop or len(nxt) > max_chars:
            cues.append((s, i, piece))
            s = i + 1
    out = []
    for k, (a, b, piece) in enumerate(cues):
        end = words[cues[k + 1][0]]["s"] if k + 1 < len(cues) else line["end"] + 0.2
        out.append({"start": words[a]["s"], "end": end, "text": piece})
    return out


def srt_time(t):
    ms = max(0, int(round(t * 1000)))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


# ------------------------------------------------------------------ commands

def cmd_voices(args):
    edge_tts = import_edge_tts()
    voices = asyncio.run(edge_tts.list_voices())
    for v in sorted(voices, key=lambda v: v["ShortName"]):
        if args.lang and not v["Locale"].lower().startswith(args.lang.lower()):
            continue
        print(f"{v['ShortName']:<40} {v['Gender']:<7} {', '.join(v.get('VoiceTag', {}).get('VoicePersonalities', []))}")


def cmd_make(args):
    edge_tts = import_edge_tts()
    need("ffmpeg")
    voices, lines = load_script(args.script)
    if not lines:
        die("the script has no lines")
    voices = assign_voices(voices, lines, args.voice, args.lang)
    out = args.out_dir
    tmp = os.path.join(out, "lines")
    os.makedirs(tmp, exist_ok=True)

    cursor, placed = args.lead_in, []
    for i, ln in enumerate(lines):
        cfg = voices[ln["who"]]
        mp3 = os.path.join(tmp, f"{i + 1:02d}_{ln['id']}.mp3")
        wav = mp3[:-4] + ".wav"
        for attempt in range(4):
            try:
                words = asyncio.run(synth_line(edge_tts, ln["text"], cfg, mp3))
                if os.path.getsize(mp3) < 512:
                    raise RuntimeError("empty audio stream")
                break
            except Exception as e:  # network hiccups are common: retry
                if attempt == 3:
                    die(f"line {ln['id']} failed after 4 attempts: {e}")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ar", str(SR), "-ac", "2",
                        "-sample_fmt", "s16", wav], check=True)
        samples, cut = trim(read_wav(wav))
        dur = len(samples) / 2 / SR
        start = cursor + ln["pause_before"]
        if ln["at"] is not None:
            if ln["at"] < cursor - 0.01:
                print(f"warning: line {ln['id']} pinned at {ln['at']:.2f}s overlaps the previous line "
                      f"(ends at {cursor:.2f}s)", file=sys.stderr)
            start = float(ln["at"])
        rec = {"id": ln["id"], "who": ln["who"], "voice": cfg["voice"], "text": ln["text"],
               "start": round(start, 3), "end": round(start + dur, 3),
               "words": [{"w": w["w"], "s": round(max(start, start + w["s"] - cut), 3),
                          "e": round(min(start + dur, max(start, start + w["e"] - cut)), 3)} for w in words]}
        placed.append((start, samples, rec))
        gap = ln["gap"] if ln["gap"] is not None else args.gap
        cursor = start + dur + gap
        print(f"{rec['start']:7.2f} -> {rec['end']:7.2f}  {ln['who']:<12} {ln['text'][:60]}")

    total = max(r["end"] for _, _, r in placed) + args.tail
    mix = array.array("h", bytes(int(total * SR) * 4))
    for start, samples, _ in placed:
        o = int(start * SR) * 2
        for j in range(len(samples)):
            k = o + j
            if k >= len(mix):
                break
            v = mix[k] + samples[j]
            mix[k] = 32767 if v > 32767 else (-32768 if v < -32768 else v)
    write_wav(os.path.join(out, "voice.wav"), mix)

    timeline = {"duration": round(total, 3), "voices": voices, "lines": [r for _, _, r in placed]}
    with open(os.path.join(out, "timeline.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(timeline, f, ensure_ascii=False, indent=1)
    if args.js:
        with open(os.path.join(out, "timeline.js"), "w", encoding="utf-8", newline="\n") as f:
            f.write("export const TIMELINE = " + json.dumps(timeline, ensure_ascii=False) + ";\n")

    srt, n = [], 0
    for rec in timeline["lines"]:
        for c in caption_cues(rec, args.max_chars):
            n += 1
            label = f"{rec['who']}: " if args.speaker_labels else ""
            srt += [str(n), f"{srt_time(c['start'])} --> {srt_time(c['end'])}", label + c["text"], ""]
    with open(os.path.join(out, "captions.srt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(srt))
    if not args.keep_lines:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nvoice.wav  {total:.2f}s  ({len(lines)} lines)\n-> {os.path.abspath(out)}")


def cmd_mux(args):
    need("ffmpeg")
    need("ffprobe")
    video, voice = os.path.abspath(args.video), os.path.abspath(args.voice)
    vdur, adur = ffprobe_duration(video), ffprobe_duration(voice) + args.offset
    total = vdur
    if adur > vdur + 0.05:
        if args.extend:
            total = adur + 0.3
        else:
            print(f"warning: the voiceover ({adur:.2f}s) is longer than the video ({vdur:.2f}s) and will be "
                  f"cut. Use --extend to hold the last frame.", file=sys.stderr)
    inputs = ["-i", video, "-i", voice]
    keep_orig = args.original != "mute" and has_audio(video)
    music_idx = None
    if args.music:
        music_idx = 2
        inputs += ["-stream_loop", "-1", "-i", os.path.abspath(args.music)]

    ms = int(args.offset * 1000)
    fg = [f"[1:a]aresample={SR},aformat=channel_layouts=stereo,adelay={ms}|{ms},apad[vo]"]
    beds = []
    if keep_orig:
        fg.append(f"[0:a]aresample={SR},aformat=channel_layouts=stereo,volume={args.original_db}dB[orig]")
        beds.append("[orig]")
    if music_idx is not None:
        fg.append(f"[{music_idx}:a]aresample={SR},aformat=channel_layouts=stereo,volume={args.music_db}dB[mus]")
        beds.append("[mus]")
    if beds:
        if len(beds) > 1:
            fg.append(f"{''.join(beds)}amix=inputs={len(beds)}:duration=longest:normalize=0[bed0]")
        else:
            fg.append(f"{beds[0]}anull[bed0]")
        if args.no_duck:
            fg.append("[vo]anull[v1];[bed0]anull[bed]")
        else:
            fg.append("[vo]asplit=2[v1][sc];[bed0][sc]sidechaincompress=threshold=0.015:ratio=12:"
                      "attack=20:release=450[bed]")
        fg.append("[bed][v1]amix=inputs=2:duration=longest:normalize=0[mix]")
    else:
        fg.append("[vo]anull[mix]")
    fg.append(f"[mix]atrim=0:{total:.3f},loudnorm=I=-14:TP=-1.5:LRA=11,aresample={SR}[a]")

    vf = []
    if total > vdur + 0.01:
        vf.append(f"tpad=stop_mode=clone:stop_duration={total - vdur:.3f}")
    tmpdir = tempfile.mkdtemp(prefix="voiceover-")
    sub_in = []
    if args.subs and args.subs_mode == "burn":
        shutil.copy(args.subs, os.path.join(tmpdir, "subs.srt"))
        vf.append(f"subtitles=subs.srt:force_style='FontName=Arial,FontSize={args.font_size},"
                  f"Outline=2,Shadow=0,MarginV=40'")
    elif args.subs:
        sub_in = ["-i", os.path.abspath(args.subs)]

    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, *sub_in,
           "-filter_complex", ";".join(fg), "-map", "0:v:0", "-map", "[a]"]
    if vf:
        cmd += ["-vf", ",".join(vf), "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-c:v", "copy"]
    if sub_in:
        sidx = len(inputs) // 2
        out_ext = os.path.splitext(args.out)[1].lower()
        cmd += ["-map", f"{sidx}:s", "-c:s", "mov_text" if out_ext in (".mp4", ".m4v", ".mov") else "srt",
                "-metadata:s:s:0", f"language={args.subs_lang}"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart",
            os.path.abspath(args.out)]
    try:
        subprocess.run(cmd, check=True, cwd=tmpdir)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    print(f"{args.out}  {total:.2f}s  (original audio: {'ducked' if keep_orig and not args.no_duck else args.original if keep_orig else 'none'}"
          f"{', music' if args.music else ''}{', subtitles ' + args.subs_mode if args.subs else ''})")


def main():
    p = argparse.ArgumentParser(description="Free neural voiceover (edge-tts) for any video.")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("voices", help="list voices")
    v.add_argument("--lang", default=None, help="locale prefix, e.g. it, en-US")
    v.set_defaults(fn=cmd_voices)

    m = sub.add_parser("make", help="synthesize a script into voice.wav + timeline.json + captions.srt")
    m.add_argument("script", help=".txt (\"Name: text\" lines) or .json")
    m.add_argument("--out-dir", default="voiceover")
    m.add_argument("--lang", default="it", help="default voice pool for unmapped speakers (it, en, es, fr, de, pt)")
    m.add_argument("--voice", action="append", metavar="NAME=VOICE[,rate=+5%%,pitch=-2Hz]",
                   help="voice for a speaker; repeatable")
    m.add_argument("--gap", type=float, default=0.45, help="silence after each line (s)")
    m.add_argument("--lead-in", type=float, default=0.4, help="silence before the first line (s)")
    m.add_argument("--tail", type=float, default=0.6, help="silence after the last line (s)")
    m.add_argument("--max-chars", type=int, default=42, help="max characters per subtitle cue")
    m.add_argument("--speaker-labels", action="store_true", help="prefix subtitles with the speaker name")
    m.add_argument("--js", action="store_true", help="also write timeline.js (ES module) for HTML animations")
    m.add_argument("--keep-lines", action="store_true", help="keep per-line audio files in out-dir/lines")
    m.set_defaults(fn=cmd_make)

    x = sub.add_parser("mux", help="put the voiceover on a video")
    x.add_argument("--video", required=True)
    x.add_argument("--voice", required=True, help="voice.wav from `make`, or any audio file")
    x.add_argument("--out", required=True)
    x.add_argument("--offset", type=float, default=0.0, help="start the voice this many seconds into the video")
    x.add_argument("--original", choices=["keep", "mute"], default="keep", help="original video audio")
    x.add_argument("--original-db", type=float, default=0.0, help="gain on the original audio")
    x.add_argument("--music", help="background music file (looped)")
    x.add_argument("--music-db", type=float, default=-16.0, help="gain on the music")
    x.add_argument("--no-duck", action="store_true", help="do not lower original audio/music under the voice")
    x.add_argument("--subs", help="captions.srt to add")
    x.add_argument("--subs-mode", choices=["soft", "burn"], default="soft")
    x.add_argument("--subs-lang", default="ita")
    x.add_argument("--font-size", type=int, default=16, help="burned-in subtitle size")
    x.add_argument("--extend", action="store_true", help="hold the last frame if the voice is longer than the video")
    x.set_defaults(fn=cmd_mux)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
