# audio ransom note

a vocal splice engine: a database of vocal stems chopped — non-destructively,
as offset ranges — into phrases and words, so new vocal performances can be
assembled over other music. magazine cut-out letters, except the letters
sing and half of them are from a different decade.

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
complete (36 retention-pond tracks: all Glorb + Blorg + Kevin Gates —
573 phrases, 6,687 words); renderer v0 built (hand-written edl -> wav).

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

## renderer

an edl (edit decision list) is hand-writable yaml — comments carry the *why*
of a splice — or json with the identical schema, for when the matcher starts
generating them. events reference a `phrase_id` / `word_id`, or a
`phrase_query` / `word_query` resolved against the db at load (resolved ids
are what get hashed and stored, so renders stay reproducible).

```bash
# proof renders from corpus v1 (local only — renders/ is gitignored)
python3 -m ransom_note.render examples/proof-phrase-dialogue.yaml
python3 -m ransom_note.render examples/proof-ransom.yaml
# -> renders/<edl-hash>.wav + renders/<edl-hash>.report.json
#    (--out path, --force to ignore cache, --no-store to skip edl rows)
```

edl shape (see `examples/` for annotated proofs):

```yaml
title: my arrangement
distribution_intent: private   # private | share_private | publish (spec §11)
engine: rubberband             # default engine; per-event override allowed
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

per event the renderer extracts core+handles sample-accurately, chooses cut
points inside the handles (energy minimum snapped to a zero crossing),
stretches/repitches, loudness-matches to the host bed (intruder slightly
under by default, `intruder_offset_db`), applies equal-power edge crossfades,
ducks the bed, then masters to a target rms with a true-peak ceiling. the
report json carries per-event applied shift/stretch/gain, chosen cut points,
warnings, and the clearance manifest. deterministic: same edl + blobs =
identical wav bytes; renders are cached by edl hash. edls are persisted to
the `edl`/`edl_event` tables (full canonical edl in `edl.edl_json`).

dsp engines, one interface, selectable per render/event — pick-by-ear
(spec §13.5) is still open; v0 makes comparison possible:

- `rubberband` — ffmpeg's rubberband filter (librubberband is linked into
  the vm's ffmpeg). the quality candidate.
- `ffmpeg` — `asetrate` + `atempo` chain. cheap classic, formants move.
- `phasevocoder` — small numpy phase vocoder in `ransom_note/dsp.py`.
  librosa is not installed on this vm and downloads are out of bounds, so
  this stands in behind the same interface until librosa lands.

rights are structural: `distribution_intent: publish` refuses to render
if any source (host included) is not `own|licensed|public_domain`;
`share_private` renders with a loud warning naming the private-only
material. corpus v1 is all `private_only`, so its renders stay local.

## say + coverage (ransom-mode driver)

```bash
python3 -m ransom_note.say "we never love the money"
python3 -m ransom_note.say --dry-run "the refrigerator is full of photosynthesis"
python3 -m ransom_note.say --gap 0.05 --seed 7 --pitch-vary 2 --artist Glorb "i got money"
python3 -m ransom_note.coverage            # what can the corpus say
python3 -m ransom_note.coverage --missing --json
```

`say` tokenizes a sentence, picks the best corpus instance per word
(confidence, duration sanity, artist variety — ranking documented in
`ransom_note/say.py`), builds an edl programmatically (free anchor,
sequential), and renders through the renderer above. joins are timed
by the gap model (`ransom_note/timing.py`, docs/timing-model.md):
per-join gaps predicted from the corpus's own word pairs, mapped to
speech-like timing with punctuation pauses — `--timing constant
--gap 0` restores the old tight butt-joins. words the corpus doesn't have are
**silently skipped in the audio** and listed in the terminal report
with the sentence's coverage % — the vocabulary is learned by driving
it. `--seed` shuffles near-tie instance choices (same seed = same
render), `--pitch`/`--pitch-vary` shift pitch globally/per-word,
`--dry-run` shows choices + skips without rendering.

`coverage` reports exact corpus-internal stats (unique words, instance
distribution, per-artist unique/exclusive words, top words) plus
coverage against a hand-assembled core-english probe list (~416
everyday words in `ransom_note/coverage.py` — a probe, not an
authority; there is no dictionary on the vm). corpus v1: 1,457 unique
words, 65.1% of the probe sayable. no "refrigerator", no "photosynthesis",
no "hello" — but "bitch" 57 times.

## phoneme verification (flag-only)

spec + shipped notes: `docs/phoneme-verification.md`. bacalima's timed
phoneme inventory (adapter subprocess, no tiling) is sequence-aligned
against each vocal stem's expected words; per word a score and flag
(`ok|bleed-lead|bleed-tail|truncated|mismatch|unverifiable`) land in
`word_verification`, with `word.phonemes` as the observed mirror.
nothing moves a boundary or changes ranking — flags sort a review
queue for oz's ear. thresholds are provisional until the calibration
sample is hand-labeled.

```bash
python3 -m ransom_note.verify sweep --limit 10   # resumable, spoken first
python3 -m ransom_note.verify status
python3 -m ransom_note.verify review --flag mismatch --word bitch
python3 -m ransom_note.verify calibration --out <dir> --per-flag 25
```

ingest runs it as the fifth stage (`--no-verify` skips where the model
is absent). measured dec 21 2026 on a heavily contended vm: ~7–10s
wall per audio-second including alignment, so the 55.5h corpus is
not an overnight sweep at current recognizer cost — see the spec doc
for the sample numbers and what remains owed.

## web interface

`web/server.py` — phone-first ui for the say driver at
ransom.casuconsulto.click (preview: ransom.preview.casuconsulto.click,
same service). passcode-gated: shell + og image public, every corpus
api and rendered wav behind oz's session cookie. runs on the cloudzy
box behind caddy because say/render need the db, blobs, and
ffmpeg/rubberband. architecture + corpus-sync path: `docs/web.md`.

deploys go through the deployment driver, service channel, slug
`ransom` — no hand-run rsync/scp to the box:

    ~/workspace/deploy-budget/driver/deploy.py ransom --channel service --what ... --why-prod ... --verified ...

preview is ransom.preview.casuconsulto.click, prod is
ransom.casuconsulto.click. a deploy counts as successful only when
the driver-minted token is observed live at `/.deploy-token` on the
deployed surface — a green command with no token is a rumor.

no audio lives in this repo — no stems, no renders, no commercial lyric sheets.
code, spec, tests, and synthetic fixtures only. stems and the database stay on
oz's machines; commercial material is private-generation only by design
(SPEC.md §11).

sibling idea, kept in the spec: "roland in the deep" — a cover made only with
Roland instruments named letters-dash-numbers (tb-303, tr-808, sh-101, d-50,
vp-330, re-201). boss pedals don't say Roland, so they're out.
