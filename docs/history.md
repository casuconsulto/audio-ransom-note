# audio ransom note — history / design notes

material moved out of the README during the newcomer readme pass: status
snapshots, deployment specifics, and design rationale that a first-time
reader doesn't need up front. the full design is in [../SPEC.md](../SPEC.md).

## status snapshot (from the old README)

spec v0.2 ([SPEC.md](../SPEC.md)); ingest pipeline built, corpus v1
complete (36 retention-pond tracks: all Glorb + Blorg + Kevin Gates —
573 phrases, 6,687 words); renderer v0 built (hand-written edl -> wav).
corpus v1 coverage: 1,457 unique words, 65.1% of the ~416-word
core-english probe list sayable. no "refrigerator", no "photosynthesis",
no "hello" — but "bitch" 57 times.

the matcher proposes splices that fit musically (prosody, pitch, duration,
energy) and rhetorically (answer, contradiction, callback); oz auditions
them in context and curates. verdicts teach the matcher taste. the
curation loop is arguably the real product.

## dsp engine notes

dsp engines, one interface, selectable per render/event — pick-by-ear
(spec §13.5) is still open; v0 makes comparison possible:

- `rubberband` — ffmpeg's rubberband filter. the quality candidate.
- `ffmpeg` — `asetrate` + `atempo` chain. cheap classic, formants move.
- `phasevocoder` — small numpy phase vocoder in `ransom_note/dsp.py`.
  librosa was not installed on the build vm and downloads were out of
  bounds, so this stands in behind the same interface until librosa lands.

## phoneme verification measurements

measured dec 21 2026 on a heavily contended vm: ~7–10s wall per
audio-second including alignment, so the 55.5h corpus is not an overnight
sweep at current recognizer cost. dec 22 sung sample (5 demucs stems,
574 words) ran 1.37s wall per audio-second — load dominates either
number. sung mismatch is mostly recognizer deafness: Aretha Franklin
"Think" 36.5% ok / 38.9% mismatch vs 81.8% ok on the spoken sample;
bleed-tail stayed near-zero (1/574). see `phoneme-verification.md` in
this directory for the sample numbers and what remains owed. thresholds
are provisional until the calibration sample is hand-labeled.

## web deployment (operator notes)

the web ui runs at ransom.casuconsulto.click (preview:
ransom.preview.casuconsulto.click, same service) on the cloudzy box (one
of the project's servers) behind caddy, because say/render need the db,
blobs, and ffmpeg/rubberband. architecture + corpus-sync path:
`web.md` in this directory.

deploys go through the deployment driver (the org's deploy tool, in the
deploy-budget repo), service channel, slug `ransom` — no hand-run
rsync/scp to the box. preview is ransom.preview.casuconsulto.click, prod
is ransom.casuconsulto.click. a deploy counts as successful only when the
driver-minted token is observed live at `/.deploy-token` on the deployed
surface — a green command with no token is a rumor.

## sibling idea

kept in the spec: "roland in the deep" — a cover made only with Roland
instruments named letters-dash-numbers (tb-303, tr-808, sh-101, d-50,
vp-330, re-201). boss pedals don't say Roland, so they're out.
