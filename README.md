# audio ransom note

a vocal splice engine: a database of vocal stems (isolated vocal tracks
from songs) chopped — non-destructively, as offset ranges into the stem —
into phrases and words, so new vocal performances can be assembled over
other music. magazine cut-out letters, except the letters sing and half
of them are from a different decade.

this is a personal/experimental project. the code, spec, tests, and
corpus manifests are in this repo; the audio itself is not — no stems, no
renders, no commercial lyric sheets. stems and the database stay on the
operator's machines, so most commands below need a locally ingested
corpus before they can do anything (see [ingest](#ingest)).

## what it does

four modes, one database:

- **phrase mode** — dialogue mashups. a host song stays musically intact;
  an intruder singer answers, contradicts, and derails it line by line,
  spliced onto the host's grid.
- **ransom mode** — type a sentence, get it performed word by word by
  different singers, magazine cut-out style. pitch and timing align to
  the host; timbre, reverb, and era mismatch is the aesthetic and stays.
- **toy tts mode** — type text, hear it performed word by word by
  different singers (sub-word units only from the operator's own material).
- **scramble suit mode** — voice-to-voice anonymization averaged/stacked
  across several voices; identifiable as scrambled is the desired aesthetic.

phrase and ransom mode are the built parts (ingest, renderer, and the
`say` driver below). the full design, including the unbuilt matcher that
proposes splices for human curation, is in [SPEC.md](SPEC.md).

## how it works

1. **ingest** turns songs into a searchable corpus: download the mix,
   separate the vocal stem, transcribe it with word timestamps, then
   segment phrases and measure energy into a sqlite database
   (`ransom.db`). audio files live in `blobs/`; phrases and words are
   just offset ranges into them.
2. **render** takes an edl (edit decision list — a hand-writable yaml or
   json list of splices) and produces a wav: each splice is extracted,
   time-stretched/repitched, loudness-matched to the host bed, crossfaded
   at energy-minimum cut points, and mastered. renders are deterministic
   and cached by edl hash, with a json report per render.
3. **say** is the ransom-mode driver: type a sentence, it picks the best
   corpus instance per word, builds an edl, and renders it. words the
   corpus doesn't have are skipped in the audio and listed in the report
   with the sentence's coverage percentage.

rights are structural: an edl marked `distribution_intent: publish`
refuses to render if any source (host included) is not
`own|licensed|public_domain`; `share_private` renders with a loud warning
naming the private-only material. commercial material is
private-generation only by design (SPEC.md §11).

## structure

```
ransom_note/   the python package (stdlib-only core)
  ingest.py    corpus ingest pipeline (resumable stages)
  render.py    edl -> wav renderer
  say.py       ransom-mode sentence driver
  coverage.py  what the corpus can say
  verify.py    phoneme verification (flag-only review queue)
  dsp.py       time-stretch/repitch engines
web/           phone-first web ui + api for the say driver
               (passcode-gated). server.py is the api tenant
               (stdlib only, cap 40mb in the lazy python host);
               render_worker.py is the K subprocess that does
               choose+render and exits; tenant.py adapts the api
               to the lazy host's /ransom prefix
examples/      annotated proof edls
tools/         corpus manifest / acquisition helpers;
               blob_alignment.py audits/aligns blobs that duplicate
               la.playa media byte-for-byte (docs/storage.md)
docs/          timing model, web architecture, phoneme verification,
               storage, and history/design notes
corpus-*.json  corpus manifests (metadata only, no audio)
SPEC.md        the full design spec
tests/         stdlib unittest suite
```

## run / use

prerequisites: python 3. the core package is stdlib-only; rendering
needs ffmpeg (the default `rubberband` engine uses ffmpeg's rubberband
filter), and ingest's heavy models (demucs for stem separation,
faster-whisper for transcription) run as subprocesses in their own
virtualenvs at operator-specific paths — see `ransom_note/ingest.py`.

```bash
# tests (stdlib only, no corpus needed)
python3 -m unittest discover tests

# ingest: one track, or all tracks in the corpus manifest
# (stages are resumable; finished stages skip)
python3 -m ransom_note.ingest --track yt:YlwBeTDFnFo
python3 -m ransom_note.ingest --all
python3 -m ransom_note.ingest --track yt:YlwBeTDFnFo --force-stage transcribe

# render a hand-written edl -> renders/<edl-hash>.wav + .report.json
python3 -m ransom_note.render examples/proof-phrase-dialogue.yaml
python3 -m ransom_note.render examples/proof-ransom.yaml

# ransom mode: type a sentence, hear it spliced together
python3 -m ransom_note.say "we never love the money"
python3 -m ransom_note.say --dry-run "the refrigerator is full of photosynthesis"
python3 -m ransom_note.say --gap 0.05 --seed 7 --pitch-vary 2 --artist Glorb "i got money"

# what can the corpus say?
python3 -m ransom_note.coverage
python3 -m ransom_note.coverage --missing --json
```

`blobs/`, `work/`, `renders/`, and `*.db` are gitignored local state.

### edl shape

```yaml
title: my arrangement
distribution_intent: private   # private | share_private | publish (spec §11)
engine: rubberband             # rubberband | ffmpeg | phasevocoder
duck_db: 3.0                   # host bed ducking under events
grid_bpm: 120                  # only needed for anchor: beat
host:                          # optional; omit for ransom clips
  external_id: yt:YlwBeTDFnFo
  stem: instrumental           # instrumental | mix | vocal
  start_s: 40.0
  duration_s: 18.0
events:
  - phrase_id: 01M9...         # or word_id / phrase_query / word_query
    at_s: 1.0                  # omit for sequential (ransom) placement
    anchor: onset              # onset | free | beat (quantize to grid)
    pitch_semitones: 3
    stretch_to_s: 4.0          # xor stretch_ratio (>1 = longer)
    gain_db: 0
    crossfade_pre_ms: 15
    crossfade_post_ms: 25
```

see `examples/` for annotated proofs. comments in an edl carry the *why*
of a splice; json with the identical schema is accepted too.

## status / notes

experimental and personal: the corpus is private, the web ui
(`web/server.py`, port 8077 by default) is passcode-gated, and several
spec'd pieces (the splice matcher, scramble suit) are design, not code.
phoneme verification (`ransom_note/verify.py`,
[docs/phoneme-verification.md](docs/phoneme-verification.md)) flags
suspect word boundaries for human review; it never moves a boundary or
changes ranking on its own.

history/design notes: [docs/history.md](docs/history.md).
