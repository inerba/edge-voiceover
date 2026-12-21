# edge-voiceover

Una skill per agenti AI (Claude Code e simili) che aggiunge un **voice over gratuito** a qualunque video: voci neurali di Microsoft Edge tramite la libreria [edge-tts](https://github.com/rany2/edge-tts), senza chiave API e senza account.

Dato un copione, produce:

- `voice.wav`: tutte le battute montate su un'unica traccia, anche con più personaggi e voci diverse;
- `timeline.json`: inizio e fine di ogni battuta e di ogni parola, per sincronizzare animazioni e sottotitoli;
- `captions.srt`: i sottotitoli già divisi in righe leggibili.

Poi mette la voce sul video: abbassa l'audio originale quando qualcuno parla, aggiunge musica di sottofondo, sottotitoli (selezionabili o incisi nel video) e porta il volume a -14 LUFS, lo standard di YouTube.

## Installazione

```bash
npx skills add inerba/edge-voiceover
```

Servono:

- [ffmpeg](https://ffmpeg.org/) nel PATH;
- [uv](https://docs.astral.sh/uv/), che installa da solo la dipendenza Python al primo avvio. In alternativa: Python 3.9+ con `pip install edge-tts` in un ambiente virtuale;
- una connessione a internet: la voce viene generata sui server di Microsoft.

## Uso

Con la skill installata, basta chiedere all'agente, per esempio: *"aggiungi un voice over in italiano a questo video"* oppure *"fai un dialogo tra due personaggi e montalo sul video"*. Se non hai già indicato le voci, l'agente ti apre una pagina con l'anteprima di ogni voce: ascolti, copi il nome di quelle che ti piacciono e glielo dici.

Lo script funziona anche da solo:

```bash
# ascolta tutte le voci gratuite di una lingua e scegli (apre una pagina nel browser)
uv run skills/edge-voiceover/scripts/voiceover.py preview --lang it --open

# solo l'elenco delle voci
uv run skills/edge-voiceover/scripts/voiceover.py voices --lang it

# copione -> voice.wav + timeline.json + captions.srt
uv run skills/edge-voiceover/scripts/voiceover.py make copione.txt --out-dir voiceover

# voce sul video, con sottotitoli
uv run skills/edge-voiceover/scripts/voiceover.py mux --video video.mp4 --voice voiceover/voice.wav --subs voiceover/captions.srt --out finale.mp4
```

Esempio di copione: [`skills/edge-voiceover/examples/dialogo.txt`](skills/edge-voiceover/examples/dialogo.txt).

```text
[voice Paziente = it-IT-DiegoNeural, pitch=-2Hz]
[voice Istruttrice = it-IT-IsabellaNeural, rate=+6%]

Paziente: Ahia! Oddio... perché mi fa male la schiena?
Istruttrice: Analisi completata. Sei in piedi da quattro ore e diciassette minuti.
[pausa 0.8]
[at 0:22]
Istruttrice: Fase uno: individua una sedia.
```

`[pausa N]` aggiunge silenzio, `[at M:SS]` fa partire la battuta successiva a quel minuto del video. Tutte le opzioni: `voiceover.py make --help` e `voiceover.py mux --help`.

## Limiti

- Il servizio gratuito di Edge offre solo una parte delle voci Microsoft. La Voice Gallery di Azure mostra anche voci a pagamento che qui non funzionano: per scegliere usate `preview`, che fa sentire solo le voci davvero disponibili. In italiano sono 8: Isabella e Diego, più 6 voci *Multilingual* che leggono anche l'italiano, a volte con un leggero accento. Per altri personaggi si può anche cambiare `pitch` e `rate` di una voce.
- edge-tts è un client non ufficiale del servizio di lettura ad alta voce di Edge: può smettere di funzionare se Microsoft cambia il servizio (di solito basta aggiornare edge-tts). Per usi commerciali, verificate voi le condizioni d'uso di Microsoft.

## Licenza

MIT
