# audio ransom note

a vocal splice engine: a database of vocal stems chopped — non-destructively,
as offset ranges — into phrases and words, so new vocal performances can be
assembled over other music.

four modes, one database:

- **phrase mode** — dialogue mashups. a host song stays musically intact; an
  intruder singer answers, contradicts, and derails it line by line, spliced
  onto the host's grid. first test case: "rolling in the deep" (Adele) x
  "creep" (Radiohead) — "we could have had it all" / "but i'm a creep".
- **ransom mode** — type a sentence, get it performed word by word by different
  singers, magazine cut-out style. pitch and timing align to the host;
  timbre, reverb, and era mismatch is the aesthetic and stays.

the matcher proposes splices that fit musically (prosody, pitch, duration,
energy) and rhetorically (answer, contradiction, callback); oz auditions them
in context and curates. verdicts teach the matcher taste. the curation loop is
arguably the real product.

- **toy tts mode** — type text, hear it performed word by word by different
  singers (sub-word units only from oz's own material).
- **scramble suit mode** — voice-to-voice anonymization averaged/stacked
  across several voices; identifiable as scrambled is the desired aesthetic.

status: spec v0.2 ([SPEC.md](SPEC.md)); ingest pipeline built, corpus v1
ingesting (36 retention-pond tracks: all Glorb + Blorg + Kevin Gates).

## ingest

```bash
# regenerate the corpus manifest from la.playa data.json (metadata only)
python3 tools/build_manifest.py

# ingest the first track (Gary Hit'Em), or one track, or all 36
python3 -m ransom_note.ingest
python3 -m ransom_note.ingest --track yt:YlwBeTDFnFo
python3 -m ransom_note.ingest --all

# re-run one stage for a track (stages are resumable; finished stages skip)
python3 -m ransom_note.ingest --track yt:YlwBeTDFnFo --force-stage transcribe

# tests (stdlib only)
python3 -m unittest discover tests
```

pipeline per track: register (download mix, hash into `blobs/`) -> separate
(demucs htdemucs, offline, in `~/workspace/venvs/whisperx`) -> transcribe
(faster-whisper small, word timestamps, offline, in
`~/workspace/suno/whisper-venv`) -> segment phrases + rms/energy analysis
into `ransom.db` (sqlite). core package is stdlib-only; heavy models run as
subprocesses in their own venvs. `blobs/`, `work/`, and `*.db` are gitignored.

no audio lives in this repo — no stems, no renders, no commercial lyric sheets.
code, spec, tests, and synthetic fixtures only. stems and the database stay on
oz's machines; commercial material is private-generation only by design
(SPEC.md §11).

sibling idea, kept in the spec: "roland in the deep" — a cover made only with
Roland instruments named letters-dash-numbers (tb-303, tr-808, sh-101, d-50,
vp-330, re-201). boss pedals don't say Roland, so they're out.
