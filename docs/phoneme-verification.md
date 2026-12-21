# phoneme verification — spec v0.1

oz, dec 21 2026: bacalima's phonemic inventory — only the inventory,
no tiling — can tell whether a ransom word cut actually contains the
word it claims to, bleed from neighbours included. this spec is the
flag-only version oz chose the same day: sequence alignment, score,
flag. no auto-adjusting boundaries.

status: spec only, no code. supersedes the verification-pass proposal
at the end of `word-instance-quality.md` (re-transcribe with whisper
and compare lemmas) — a phoneme recognizer with no language model is
the better ear for this, because whisper's language model is exactly
what papers over a bad cut by hearing the word it expects.

## problem

word boundaries come from whisper timestamps, which are contiguous
guesses (median neighbour gap 0s), plus energy-based heuristics:
tails extend up to 180ms, onsets walk back up to 40ms
(`docs/word-instance-quality.md`, dec 12–13 fixes). nothing ever
checks the result. three failure classes are known to exist and are
invisible to stored metadata:

1. **bleed** — neighbour phonemes inside the cut, leading or trailing.
2. **truncation** — the cut clips the word's own first or last
   phonemes (the "BI" bitch instances).
3. **mislabel** — the slice does not contain the word at all (the
   Tommy Wright III "bitch" instance, whisper conf 0.95, plausible
   duration; undetectable from confidence/duration/rms).

the schema anticipated a fix: `word.phonemes` exists and is populated
for 0 of 483,035 words (checked dec 21 2026).

## proof (dec 21 2026, before this spec)

one phoneme-only pass over an 11s, 24-word ransom render, phonemes
bucketed by render window, scored against the closest english
pronunciation in ipa-repo with bacalima's articulatory edit distance
(score = 1 − distance / max(len expected, len observed)).
mean 0.68, median 0.63. report + raw data:
`~/workspace/proactivity/ransom-bacalima-proof/`.

- bleed is visible as extra edge phonemes: moon observed
  `m u n l ɪ k` (word perfect, next source sound on the tail);
  first "the" observed `m ɪ ŋ ð ə` (a whole syllable before the word).
- truncation/missing chunks show as low scores: philosopher 0.58,
  initial `f ə` missing; refrigerator 0.51 on a 0.36s core for a
  five-syllable word.
- clean cuts score clean: whispered 1.00, under 1.00, rickety 0.93,
  monkey 0.86, electric 0.84.
- false alarms exist: purple (Prince, sung) observed only `t`,
  score 0.26. the cut may be fine; a speech-trained recognizer
  cannot hear it. this is why the output is a flag, not a verdict.
- cost: phoneme-only pass 22s wall including model load for 11s of
  audio; the same render with tiling took 196s. tiling is ~89% of
  the cost and none of the value here. it is not used.

## design

### core / adapter boundary

- **adapter (bacalima side):** audio in → timed phoneme inventory
  out: list of `{phoneme, start_ms, end_ms, conf}`. this already
  exists as `bacalima.audio.transcribe`; the cli just does not print
  per-phoneme times. no lexicon, no tiling, no invented spelling
  crosses this boundary. ransom does not import bacalima's decoder.
- **core (ransom side):** expected-phoneme lookup, sequence
  alignment, scoring, flagging, storage. core knows words and
  phoneme sequences; it does not know what a wav2vec2 is. a second
  recognizer later is a new adapter, not a core change.
- **expected pronunciations** come from ipa-repo `repo.db` (english),
  a dictionary lookup, not a search. words absent from the lexicon
  (names, slang, coinages) are `unverifiable`, which is a distinct
  state from `flagged` — absence of a dictionary entry is not
  evidence against a cut.

### unit of work: the stem, not the cut

one recognizer pass per vocal stem, producing one timed phoneme
stream for the whole stem. then align the stem's expected word
sequence (the whisper transcript, in order, with stored spans as
priors) against that stream. per-cut inference is rejected: 483k
little model runs, and isolated cuts hide the neighbours, which is
where bleed lives.

the proof's window-bucketing is explicitly not the design: ransom
tails overlap the next onset by design (up to 180ms, ducked), so
velvet's final `t` landed in butterfly's window and because's `z`
in the next the's. bucketing manufactures bleed. sequence alignment
assigns each observed phoneme to exactly one word (or to nobody),
so overlap in the render does not corrupt the accounting. note the
alignment runs on the source stem, where words are sequential —
render-time overlap never enters it.

### alignment

dynamic-programming alignment (needleman-wunsch shape) of:

- expected: concatenation of each word's expected phonemes, word
  boundaries marked, multiple pronunciations per word allowed
  (closest-of-N, with the upward bias recorded — see scoring).
- observed: the stem's timed phoneme stream.

costs reuse bacalima's articulatory-feature substitution cost
(`bacalima/phonemes.py: sub_cost`, `edit_distance`) so `p`→`b` is
cheap and `p`→`s` is not. insertion cost (observed phoneme assigned
to no expected phoneme) and deletion cost (expected phoneme not
heard) are parameters, initially equal to a mid-range substitution.
stored word spans act as a soft prior: aligning a word's phonemes
far from its stored span costs extra, so the alignment cannot drift
a whole phrase to find a prettier match. the prior weight is a
parameter, tuned on the calibration set below, not guessed once.

outputs per word:

- `observed_phonemes`: the observed phonemes aligned to this word.
- `score`: 1 − alignment distance for the word /
  max(len expected, len observed), same formula as the proof so
  proof numbers stay comparable.
- `lead_bleed` / `tail_bleed`: observed phonemes aligned to the word
  but outside its expected sequence at the edges, with their times —
  the moon `l ɪ k` and the `m ɪ ŋ` cases, named separately because
  they are the actionable ones (they say *where* the boundary is
  wrong, and by how much).
- `missing`: expected phonemes with no observed counterpart,
  especially initial/final (truncation signature).
- `aligned_start_s` / `aligned_end_s`: times of the first/last
  observed phoneme aligned to the word. recorded as evidence for a
  future boundary proposal; **not applied** in this spec.

### normalization

expected and observed go through the same canonicalization
(`bacalima/phonemes.py: canonical_seq`) or scores lie. known trap
from the proof: r-colored vowels collapse (`ɝ`→`ə`) while `əl`
survives, so purple's expected form was `p ə p ə l` and every
r-word would score artificially low. canonicalization is shared
code with one owner (bacalima's phonemes module), imported by both
sides; ransom does not grow a second copy that drifts.

dialect/reduction variants (gonna, wanna, sung vowel stretching,
held vowels as repeated frames) are handled by tolerance, not by
enumerating variants up front: substitution costs already make
nearby vowels cheap, and held-vowel duration is not scored — only
the phoneme sequence is. if calibration shows a systematic
false-flag class, it gets a named allowance then, with evidence.

### flags, not verdicts

per word, one of:

- `ok` — score above threshold, no significant edge bleed.
- `bleed-lead`, `bleed-tail` — edge phonemes present beyond a
  count/confidence floor.
- `truncated` — initial or final expected phonemes missing.
- `mismatch` — score below threshold without a cleaner explanation;
  the mislabel class lives here.
- `unverifiable` — no dictionary pronunciation, or recognizer
  confidence too low across the span to say anything.
- `sung-suspect` — low score on material marked/known sung. same
  evidence, weaker claim. (how "sung" is known per word is an open
  question below; until then this flag may not exist and purple-type
  false alarms land in `mismatch`, which is acceptable for v1
  because flags only sort a review queue.)

thresholds are calibrated, not chosen: run the pass over a sample
of stems, hand-label a few hundred words by ear (oz, or tacitus
rendering isolated cuts for oz), and set thresholds where flag
precision is high even if recall is partial. a flag that cries wolf
on sung material will be ignored within a week, and an ignored flag
is worse than none.

**nothing in this spec moves a boundary, deletes an instance, or
changes ranking automatically.** flags feed: (1) a review queue,
(2) optionally, later, a ranking penalty shaped like the existing
quality floor — only after calibration shows flag precision earns
it, and only with oz's go. auto-adjusting boundaries until the
recognizer is happy is rejected by name: it overfits a
speech-trained model on sung, separated, reverbed audio and would
chop natural tails that sound fine to a human. the ear remains the
judge; this just tells the ear where to listen.

### storage

new table, not columns smeared onto `word` (provenance: which model,
which version, when — rerunning with a better recognizer must not
destroy the old evidence):

```sql
create table word_verification (
  word_id text not null,
  model text not null,          -- e.g. wav2vec2-xlsr-53-espeak-cv-ft-int8
  model_sha256 text not null,
  run_at text not null,
  expected_phonemes text,       -- canonical, space-joined
  observed_phonemes text,       -- canonical, space-joined
  score real,
  flag text not null,           -- ok|bleed-lead|bleed-tail|truncated|
                                -- mismatch|unverifiable|sung-suspect
  lead_bleed text, tail_bleed text, missing text,
  aligned_start_s real, aligned_end_s real,
  primary key (word_id, model_sha256)
);
```

`word.phonemes` gets filled with the observed sequence from the
latest run as a convenience mirror (it has been empty since the
schema was written; this is what it was for), but
`word_verification` is the record.

### running it

- ingest: after segment, one phoneme pass over the vocal stem,
  align, store. ingest is already resumable/staged; verification is
  one more stage with the same skip-if-done rule.
- backfill: a resumable sweep over existing stems, stem by stem,
  checkpointed, runnable overnight. cost estimate from the proof:
  ~2s wall per audio-second including model load amortized over a
  stem, on a contended vm; corpus total is an overnight job, not a
  week. measure on the first ten stems before committing to the
  sweep; if it is slower than 4x realtime, backfill spoken-word
  stems first (highest value: cleanest recognizer conditions,
  most say-mode material) and sung stems later.
- the recognizer runs where bacalima already runs (vm, int8 onnx,
  356MB). the box does not get this job.

### tests

- synthetic: flite/espeak-voiced known sentences with planted bleed
  (neighbour syllable spliced onto a cut) and planted truncation;
  flags must name the planted class.
- regression: the dec 21 proof sentence — moon flags bleed-tail,
  first "the" flags bleed-lead, philosopher flags truncated,
  whispered/under/rickety stay ok, purple flags mismatch or
  sung-suspect but never ok.
- known mislabel: the Tommy Wright III "bitch" instance from
  `word-instance-quality.md` must flag mismatch; the clear Glorb
  instances must not.
- alignment unit tests: overlap accounting (a phoneme is assigned
  to at most one word), prior prevents phrase-scale drift,
  closest-of-N pronunciation choice is recorded.

### acceptance

1. verification stage runs in ingest and as a backfill sweep,
   resumable, with per-stem progress.
2. calibration sample hand-labeled; thresholds set from it;
   flag precision on the sample reported in the doc, not asserted.
3. review queue: flagged instances listable by flag class and word,
   each with observed vs expected phonemes and a renderable isolated
   cut, so oz's ear can confirm or dismiss in seconds.
4. no boundary, ranking, or coverage behavior changes in v1.
   ranking integration is a separate decision after calibration.

## open questions

- sung detection per word: f0 stability / vibrato from existing
  stem analysis, artist-level prior, or just accept sung false
  alarms in `mismatch` for v1? (lean: accept for v1, measure how
  many flags are sung before building a detector.)
- expected pronunciations for slang/names absent from ipa-repo:
  leave unverifiable, or derive from whisper's own hearing of other
  instances of the same word (corpus-internal consensus)? consensus
  risks ratifying a systematic mislabel; unverifiable is honest.
- short words (a, the, to): 1–2 phonemes, scores are coarse and
  neighbours dominate. the proof showed `to` observed as `s t ə b`.
  maybe short words get bleed flags only, no mismatch flag.
- does the aligned span ever get promoted to a boundary proposal
  (human-approved, per word or per class)? future spec if the flags
  prove precise; explicitly not this one.
