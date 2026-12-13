# word instance quality — truncated / mislabeled instances

oz report dec 13, 2026 ~13:20 cst: repeated "bitch" renders cut off
("BI"), the Tommy Wright III instance doesn't say bitch at all, some
Glorb instances are clear. diagnosis + fix, same day.

## root causes (evidence)

three separate things were stacked:

1. **final-consonant clipping in the tail cut.** whisper often ends a
   word inside the closure of its final affricate/fricative (/tʃ/ in
   "bitch"). past the core sits a near-silent closure dip, then the
   frication burst. `dsp.tail_cut_s` read the dip as decayed-below-
   floor or as a trough before a next-word attack and cut before the
   burst — before the consonant that makes the word. spectral check
   of a clear Glorb render: high-frequency (>4khz) energy ratio
   0.8–0.94 through the tail, still 0.82 in the final window — the
   slice ended mid-frication. the 25ms post edge fade then ate more
   of what remained.
2. **no quality floor in instance ranking.** 23 of 67 bitch*
   instances are <0.20s, 8 have confidence <0.5. default ranking
   already preferred sane instances (x8 seeds 0–3 all picked
   0.30–0.38s / conf ≥0.95), but variety/reuse penalties and artist
   bias had no floor to stop at — nothing prevented selection from
   descending into truncated slices.
3. **whisper mislabel with high confidence.** the top-ranked Tommy
   Wright III instance (Still Pimpin 46.84–47.22, conf 0.95, 0.38s)
   does not contain the word: re-transcribing a ±1.5s window hears
   "magic / they told me to try to play low" across the core, the
   single-word render transcribes as "thank you", and the slice has
   ~zero high-frequency frication energy throughout. of the other
   Tommy instances: 23.68 re-transcribes as "bitch" aligned to the
   core; 36.78 hears "beats"; 150.24 hears "bitch" starting ~120ms
   after the stored start. confidence does not detect this class.

## fix shipped dec 13, 2026

- `dsp.tail_cut_s`: affricate guard — no cut in the first 50ms past
  the core (closure dip gets its chance to burst); decay cut needs
  3 consecutive sub-floor windows; trough/next-word cut requires a
  sustained, loud rise (2 windows > trough+12db and within 10db of
  core peak).
- `render.py`: tail cap 120ms → 180ms; post edge fade capped at 5ms
  in boundary-extend mode; join crossfade cap follows the tail cap.
- `say.py`: quality floor — if any instance has confidence ≥0.45 and
  duration within [max(0.10s, 0.4×expected), max(1.2s, 4×expected)],
  instances below the floor are excluded; if none clear it, the full
  pool stays (coverage never collapses). duration penalty is now
  asymmetric: too-short penalized ~2x harder than too-long, because
  short = truncated consonant, long = dead air.
- tests: affricate closure synthetic, silent-tail min extension,
  quality floor exclusion under bias/repetition, floor fallback.

## not fixed by this: mislabels (proposal, needs oz go)

cause 3 is undetectable from stored metadata (conf 0.95, plausible
duration/rms). the general fix is a **verification pass**, proposed
not run: re-transcribe each word in a ±1.5s context window (or reuse
phrase-level re-transcription), store agreement (lemma heard near
the stored span, offset) as a quality column, and let ranking treat
disagreement like the quality floor. corpus-wide re-transcription is
an ingest-scale job and a schema change, so it waits for oz. until
then, individual mislabels like the Tommy instance can still be
picked — artist bias toward Tommy Wright III will keep surfacing it.
hand-editing db rows to hide single instances was explicitly not
done; the verification column is the honest version of that.
