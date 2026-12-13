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

- spoken-word calibration: Alan Watts / Jello Biafra aren't ingested
  yet; when they land, fit speechiness against real speech gaps
  instead of asserting it.
- stretch prediction (duration normalization toward word-class
  typical) deliberately not in v0 — gap first, ear-check, then decide.
- oz's ear on defaults: floor 25ms, scale 0.55, punct pauses.
