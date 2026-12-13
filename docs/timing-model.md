# timing model v0 — gap prediction for say mode

oz, dec 12 2026: slices should land "more like spoken speech
changing voices rapidly than just a bunch of discrete chopped up
vocal samples." keep the voice/pitch mismatch; plausible timing,
not seamlessness.

## the catch

the corpus is mostly sung and whisper word boundaries are
contiguous: 88% of consecutive in-phrase word pairs have a natural
gap of exactly 0s (8,852 pairs measured dec 12, 2026). sung gaps
are grid-locked, not speech. a model trained naively re-learns
"gap = 0".

## shape (ransom_note/timing.py)

1. **ridge regression** (numpy — sklearn isn't installed, downloads
   out of bounds) learns gap *propensity* from the corpus's own
   consecutive word pairs: in-phrase pairs plus phrase-boundary
   pairs (last word of a phrase -> first of the next, same song),
   where real pauses live. label = `next.start - prev.end` clamped
   [0, 0.8]s, target `log1p(ms)`.
2. **speechiness transform** at inference maps propensity to
   speech-like timing: 25ms floor + speechiness × (0.55 × predicted
   + punctuation pause) + 15ms on artist change + seeded jitter
   ±12ms (repeated tokens like "d d d d" must not collapse to one
   interval). clamped [-80ms, 600ms]. punctuation comes from the
   typed sentence (comma 160ms … period 320ms at speechiness 1);
   training phrases have no punctuation, so phrase-final is the
   training-side proxy.

features: prev/next length, vowels, syllables, log durations +
ratio, function-word flags, confidence, prev rms, edge letter
classes (vowel/plosive), same-lemma, phrase-final, position in
sentence, corpus log-frequency. f0 is null corpus-wide, so no
pitch features yet.

## numbers (first train, dec 12 2026, corpus mid-v2-ingest)

- 9,624 pairs (778 phrase-final), 84.8% zero labels, median 0s,
  p90 160ms, mean 46ms.
- holdout by song (1,703 pairs): mae 57ms vs 61ms constant-0 /
  constant-median baseline. modest — most of the signal is
  "phrase-final or not" — but it beats the constant it replaces,
  and the speechiness layer is what makes it sound like speech.

## numbers (retrain, dec 13 2026, corpus v2 complete + waits)

- 25,650 pairs (2,097 phrase-final), 87.8% zero labels, median 0s,
  p90 100ms, mean 45ms. spoken pairs (Alan Watts / Jello Biafra):
  3,798.
- holdout by song (4,873 pairs): mae 45.6ms vs 43.4ms constant-0.
  absolute error dropped from the first train (57ms), but the model
  no longer beats the constant on mae — with 88% zero labels the
  constant is hard to beat on average error, and the ridge
  underpredicts phrase-final pauses (predicted mean 85ms vs label
  mean 352ms on holdout phrase-final pairs; log target + shrinkage).
  what the model still buys is *variation*: which joins breathe
  more, ranked by word shape and phrase position, which the
  speechiness transform then scales. mae is the wrong scoreboard
  for that; oz's ear is the right one.
- spoken-word calibration check: whisper boundaries are contiguous
  for real speech too — 95.1% of spoken in-phrase gaps are exactly
  0, same artifact as sung. fitting speechiness to that re-learns
  "gap = 0". phrase-final spoken gaps (median 540ms) are biased
  upward by the segmenter, which splits phrases on long pauses.
  so speechiness stays asserted, now with evidence instead of
  hope. train() reports the spoken stats every run; if word
  boundaries ever get better, the zero-frac will move and fitting
  becomes possible.

## weights are data

`ransom_note/timing_weights.json` is derived from the private_only
corpus: gitignored like the db, never committed. it rides the
deploy sync set (inside `ransom_note/`) so the box gets it via the
driver. no weights file -> hand-set heuristic fallback, same shape.

retrain as the corpus grows (read-only db, safe during ingest):

```
python3 -m ransom_note.timing train
```

## controls

- say cli: `--timing model|constant` (default model), `--speechiness`
  (1 = speech, 0 = tight sung joins), `--gap` becomes an offset
  added to predicted gaps under model timing.
- web api: `timing`, `speechiness` params on `/api/say`, same
  defaults.

## owed / next

- spoken-word calibration: checked dec 13 2026 (above) — whisper
  boundaries make speech gaps unmeasurable in-phrase; revisit only
  if boundary quality changes. a forced-alignment pass would be
  the real fix, and it would help slicing too.
- stretch prediction (duration normalization toward word-class
  typical) deliberately not in v0 — gap first, ear-check, then decide.
- oz's ear on defaults: floor 25ms, scale 0.55, punct pauses.
