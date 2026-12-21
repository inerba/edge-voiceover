---
name: edge-voiceover
description: Free neural voiceover (Microsoft Edge voices via edge-tts, no API key) for any video. Use when the user wants a voiceover, narration, a dubbed dialogue between characters, or text-to-speech added to a video, or needs spoken audio with word-level timings to sync an animation or subtitles.
---

# Edge voiceover

`scripts/voiceover.py` (next to this file) turns a script into spoken audio with Microsoft Edge's neural voices through the `edge-tts` library: free, no account, no API key. It writes the audio, a timeline with the start and end of every line and word, and an SRT file, then lays the voice onto any video. Run `--help` on any command for every flag; this file keeps what `--help` cannot tell you.

## Steps

1. **Check the tools.** Run `ffmpeg -version` and `uv --version`. With `uv`, call the script as `uv run <skill-dir>/scripts/voiceover.py ...`: it installs `edge-tts` on its own. Without `uv`, create a virtual environment and `pip install edge-tts` in it (a system-wide pip install can be refused). Done when `voiceover.py voices --lang it` prints a list of voices.
2. **Let the user pick the voices**, unless they already named them. Run `voiceover.py preview --lang <lang> --open`: it records the same sample sentence with every free voice of that language, multilingual voices included, and opens a page where the user listens and copies the names they like. Give the user the path of the page's `index.html` too, then wait for their choice. Done when every speaker has a voice the user chose, or the user told you to choose.
3. **Write the script** as a `.txt` file in the format below, one spoken line per row, in the language of the video, with a `[voice ...]` row for each chosen voice. Ask the user for the text only when they have not given it or asked you to write it. Done when every line has a speaker and every speaker has a voice.
4. **Synthesize:** `voiceover.py make script.txt --out-dir voiceover`. Add `--js` when an HTML/JS animation will read the timings. Done when the command prints `voice.wav` and its duration with no warnings; an `overlaps the previous line` warning means an `[at]` mark is too early: move it or shorten the line before it.
5. **Sync, when you build the video yourself.** Drive every visual beat from `voiceover/timeline.json` (or `timeline.js`): `lines[].start/end` for scenes, `lines[].words[].s` to hit a beat on a specific word. Never hard-code times read off the audio; regenerate and re-read the timeline after any text change.
6. **Lay it on the video:** `voiceover.py mux --video in.mp4 --voice voiceover/voice.wav --out out.mp4`, adding `--subs voiceover/captions.srt` for subtitles. Use `--offset` to start the voice later, `--extend` when the voice outlasts the video, `--music` for a background bed.
7. **Verify** before handing over: duration with `ffprobe`, loudness with `ffmpeg -i out.mp4 -af ebur128=framelog=quiet -f null -` (target about -14 LUFS), and one or two frames extracted with `ffmpeg -ss <t> -i out.mp4 -frames:v 1 frame.png` when subtitles are burned in. Tell the user what you could not check, such as listening to the result.

## Script format

Plain text, UTF-8:

```text
# comment
[voice Anna = it-IT-IsabellaNeural, rate=+6%]
[voice Marco = it-IT-DiegoNeural, pitch=-2Hz]

Anna: Benvenuti. Oggi vediamo come funziona.
Marco: Davvero? Fammi vedere.
[pause 1.2]
[at 0:42]
Anna: E qui arriva la parte importante.
```

- `Name: text` is a spoken line; a row without `Name:` goes to the speaker `narrator`.
- `[voice Name = <voice>, rate=±N%, pitch=±NHz, volume=±N%]` assigns a voice. `--voice "Name=<voice>,rate=+5%"` on the command line does the same and wins.
- `[pause 1.2]` (or `[pausa 1.2]`) adds silence before the next line, on top of the default `--gap`.
- `[at 42]` or `[at 0:42]` pins the next line to that time, to match a moment in an existing video.
- A `.json` script also works: `{"voices": {"Anna": "it-IT-IsabellaNeural,rate=+6%"}, "lines": [{"who": "Anna", "text": "...", "gap": 0.6, "at": 12.0}]}`.

## Voices

- Speakers without a voice get one from the `--lang` pool (default `it`: Isabella, then Diego). `it`, `en`, `es`, `fr`, `de`, `pt` have pools; for any other language, map every speaker with `--voice`.
- The free Edge service offers a subset of Microsoft's voices: the Azure Voice Gallery also shows paid voices that fail here, so send the user to `preview`, never to that gallery. For Italian it has two native voices, `it-IT-IsabellaNeural` (female) and `it-IT-DiegoNeural` (male), plus the *Multilingual* voices (e.g. `en-US-AvaMultilingualNeural`), which read any language with a possible slight accent. A further character can also reuse a voice with a different `pitch` and `rate`.
- `voices --lang <lang>` lists the native voices of a language followed by the multilingual ones; `--no-multilingual` drops the latter.
- Punctuation shapes delivery: `...` gives a hesitation, `!` and `?` change the intonation. Numbers read better written as words ("quattro ore") when the exact pronunciation matters.

## Outputs of `make`

- `voice.wav`: 48 kHz stereo, every line placed on one track.
- `timeline.json`: `duration`, `voices`, and `lines[]` with `id`, `who`, `voice`, `text`, `start`, `end`, `words[]` (`w`, `s`, `e` in seconds).
- `captions.srt`: cues split at punctuation, at most `--max-chars` characters; `--speaker-labels` prefixes the speaker name.

## What `mux` does

Keeps the original audio and lowers it under the voice (ducking) unless `--original mute` or `--no-duck`; loops `--music` under everything; normalizes to -14 LUFS / -1.5 dBTP; copies the video stream untouched unless subtitles are burned in (`--subs-mode burn`) or the last frame is held (`--extend`), which re-encode with x264. Soft subtitles go in as a selectable track (`mov_text` in MP4).

## Limits

- It needs internet: every line is synthesized on Microsoft's servers. A failed request is retried four times.
- `edge-tts` is an unofficial client of the Edge read-aloud service, not a paid API with a contract. It can stop working when Microsoft changes the service; updating `edge-tts` usually fixes it. Before using the voices in commercial work, tell the user to check Microsoft's terms themselves.
