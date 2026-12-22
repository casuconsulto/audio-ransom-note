# phoneme verification — spec v0.1

oz, dec 21 2026: bacalima's phonemic inventory — only the inventory,
no tiling — can tell whether a ransom word cut actually contains the
word it claims to, bleed from neighbours included. this spec is the
flag-only version oz chose the same day: sequence alignment, score,
flag. no auto-adjusting boundaries.

status: built dec 21 2026 (see "shipped" at the end); thresholds
provisional, calibration labeling and the full backfill decision are
owed. supersedes the verification-pass proposal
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

## shipped (dec 21 2026)

built as spec'd, flag-only: `ransom_note/verify.py` (core: DP sequence
alignment with soft span prior + hard 0.5s band, closest-of-N
pronunciations recorded per word, lead/tail bleed + missing + aligned
span, provisional thresholds in `Thresholds`), `ransom_note/
_phoneme_worker.py` (adapter: bacalima inventory only, subprocess in
the transcribe venv, no tiling anywhere), `word_verification` table +
`word.phonemes` mirror, fifth ingest stage (skip-if-done, `--no-verify`
opt-out), resumable sweep (spoken first, per-stem checkpoint in
`ingest_stage`, failure costs one stem), review queue by flag/word
with optional isolated cuts, calibration sample generator (manifest
written before cuts render). canonicalization/substitution costs are
loaded from bacalima's `phonemes.py` file — one owner, no copy.

proof level: unit + fixture + fake-adapter integration tests
(144 tests total, 1 skipped integration), plus a real sample run and
real window checks below. no boundary/ranking/coverage behavior
changed.

### measured sample (dec 21 2026, heavily contended vm, load 12–21)

first spoken stems, shortest first. 2 stems completed end-to-end
(exurb1a, 35s + 75s audio, 391 words) before adapter failures on the
next 3 (empty stderr, worker rss ~2gb — oom-kill shape under
contention; returncode is now recorded in the failure detail).
flag distribution on the 391: ok 320 (81.8%), mismatch 28 (7.2%),
truncated 20 (5.1%), bleed-lead 17 (4.3%), unverifiable 6 (1.5%),
bleed-tail 0. no bleed-tail in clean spoken material is plausible
(tails align to the next word) but unproven until sung stems run.

cost, measured: 240s wall for 35s audio and 727s for 75s audio,
alignment included — roughly 7–10s wall per audio-second under that
contention, adapter-dominated (align 32–44s of it before pruning).
the spec's "~2s per audio-second, overnight corpus" estimate does
not survive contact: 307 vocal stems / 55.5h audio (160 spoken /
45.1h, 147 demucs / 10.5h) is days-to-weeks of wall at measured
rates, not a night. full backfill was NOT launched. options when
oz decides: spoken-only subset, a smaller/faster phoneme model, or
accepting a long resumable sweep. the sweep is ready and resumes
where it stopped (failed stems retry first).

two cost traps found by measuring: lexicon lookup must be indexed
(`lower(word)=?` full-scanned ipa-repo at ~66s/word; `word=?` is
0.01s), and alignment needs its band/pruning (unpruned DP was
32–44s/stem under load).

### known-instance checks (real audio, windowed)

full-stem runs of the Tommy/Glorb stems were not done (cost above);
instead 6s windows around the instances, same adapter + alignment:
Tommy Wright III "bitch" @46.84 (the mislabel) flags **mismatch**,
score 0.59, expected `b ɪ tʃ`, observed `t i t`. clear Glorb "bitch"
(KFC @36.56) flags **ok**, score 0.92, observed `p ɪ tʃ`. raw:
`~/workspace/proactivity/ransom-bacalima-proof/tommy-glorb-window-check.json`.
the stored-rows integration test (`RANSOM_VERIFY_INTEGRATION=1`)
asserts the same once those stems are verified in a sweep.

### calibration

sample generated from the verified stems: 93 instances
(bleed-lead 17, mismatch 25, ok 25, truncated 20, unverifiable 6)
with isolated cuts and blank labels at
`~/workspace/proactivity/ransom-bacalima-proof/calibration-sample/`.
thresholds in code are provisional (ok ≥0.72, mismatch <0.55, bleed
≥2 edge phonemes at mean conf ≥0.30 with core ≥0.55, truncated =
edge missing with ≥50% recognizable) until oz labels that sample;
flag precision is therefore not yet reported, per acceptance #2.

### sung sample (dec 22 2026, oz's pick)

5 demucs vocal stems, 248.7s audio, 574 words, sequential sweep:
Glorb "Ocean's Eleven" (23.6s, 90w), Jello Biafra "Names for Bands"
(26.2s, 65w), Glorb "White Christmas" (29.8s, 77w), Kevin Gates
"Fuk Em" (29.8s, 90w), Aretha Franklin "Think" (139.4s, 252w).
aggregate: ok 319 (55.6%), mismatch 147 (25.6%), truncated 73
(12.7%), unverifiable 23 (4.0%), bleed-lead 11 (1.9%),
bleed-tail 1 (0.2%). spoken sample for comparison (391w): ok
81.8%, mismatch 7.2%, truncated 5.1%, bleed-lead 4.3%,
unverifiable 1.5%, bleed-tail 0. cost 340.9s wall total, 1.37s
wall per audio-second — far cheaper than dec 21's contended
7–10s, so backfill arithmetic depends heavily on vm load; do not
quote either number alone.

classification correction (oz, dec 22): Jello Biafra is spoken
word, not sung — demucs separation is not a sung detector, and
the sweep's sung-first ordering conflated the two. excluding
Jello, the sung aggregate is 268/509 ok (52.7%), mismatch
27.5%, truncated 13.8%. any `sung-suspect` handling needs a
real sung signal, not separation method.

per stem, the spread is the finding: Glorb rap stems
land 78–80% ok (mean score 0.83–0.86), Kevin Gates 48.9% ok
(mean 0.61, mismatch 32.2%), Aretha 36.5% ok (mean 0.56,
mismatch 38.9%, truncated 19.8%). melodic sung material is
where the recognizer fails, exactly the purple shape at scale:
Aretha "Think," @92.52 expected `θ ɪ ŋ k`, observed `æ`;
"soul." @91.56 expected `s o l`, observed `a`; "freedom."
@57.24 (1.78s held) expected `f r i d ə m`, observed
`ʌ p e r b ʌ`. same stem, same word, clean instances exist
("Think" @93.72 scores 1.0), so mismatch on sung stems is
mostly recognizer deafness, not bad cuts — a `sung-suspect`
distinction or artist-level prior would earn its keep before
any ranking use. bleed-tail stayed near-zero even sung (1/574:
Kevin Gates "in," @10.28, tail `i ɪ`); bleed-lead examples look
like real neighbour onsets (Jello "the" @18.06 lead `k t s`,
Glorb "beautiful" @8.20 lead `ð ə`).

one bug found and fixed by this sample: alignment drift could
empty a layer and the fallback stored `pi=None` for a word with
pronunciations, crashing the stem in results (Aretha first
attempt). fallback now keeps a valid pronunciation index;
regression test added. failure cost one stem, retry completed it.

small sample caveat: 5 stems, one truly melodic singer. rates
above are shape, not population numbers.

### owed

1. oz calibration labeling -> real thresholds + precision numbers.
2. full backfill decision (cost above; spoken-only vs model swap vs
   long sweep). sweep command is ready and resumable either way.
3. `sung-suspect` handling before any ranking use: sung mismatch
   is mostly recognizer deafness per the dec 22 sample.
