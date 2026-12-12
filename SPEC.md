# audio ransom note — vocal splice engine — spec v0

status: draft v0.2, discussion stage, no engine code yet (oz, dec 11, 2026;
decisions folded in same night: ingest-first, pond corpus v1, toy tts mode,
scramble suit mode)
origin: "half-baked ideas" side chat, dec 11, 2026 — "roland in the deep" typo,
then "rolling in the deep" (Adele) x "creep" (Radiohead), then the generalization.
extracted to its own chat ("audio ransom note — vocal splice engine") the same night
at oz's request. this spec is the extraction artifact, not a build authorization.

tl;dr: a database of vocal stems chopped — non-destructively, as offset ranges —
into phrases and words, so new vocal performances can be assembled over other
music: phrase-level dialogue mashups (one singer answering/contradicting/derailing
another inside a host song), word-level ransom notes (a sentence nobody ever
sang, performed word by word by different singers), a toy text-to-speech
mode, and a scramble-suit voice anonymizer — all on the same database (§10). the matcher proposes, oz
auditions and curates, the renderer stretches/repitches each splice onto the
host's grid. the curation loop is arguably the real product; the matcher is a
proposal generator for it.

---

## 1. purpose

build a programmatic vocal-splice instrument:

- ingest songs, separate vocal stems, time-align lyrics to words, segment phrases.
- store every phrase and word as an offset range into a stem stored once.
- given a host track (instrumental + its own vocal, with replaceable slots) and
  one or more intruder artists/songs, propose splices that fit the slot musically
  (prosody, pitch, duration, energy) and rhetorically (answer, contradiction,
  derailment, callback, sentence-finished-wrong).
- render an edit decision list (edl) to audio: each splice time-stretched and
  repitched onto the host's beat/key, loudness-matched, placed in a reverb space,
  with crossfades that respect sung legato.
- learn oz's taste from audition verdicts, so proposals get funnier, not just
  more correct.

reference point: Neil Cicierega's Mouth Sounds trilogy is the collision aesthetic.
this is dialogue, not just collision — phrases that answer each other, callbacks
across a song, density that grows, an intruder with a character arc. and unlike a
hand-made mashup, new ones should be generatable: same database, new host, new
intruder, new sentence.

## 2. non-goals

- not a voice cloner / ai singer. every audible syllable is a real recorded
  performance by a named artist. ransom mode only re-sequences words that were
  actually sung. the one deliberate exception is toy tts (§10): sub-word
  (syllable/phoneme) units may assemble words nobody sang, but only from
  `own`-rights material — oz's voice, oz's archive, consenting collaborators.
  commercial artists stay word-level quotation only, in every mode. that line
  is the difference between quoting a singer and ventriloquizing one.
- not a general daw. no midi sequencing, no mixing console, no plugin hosting.
  the edl is the arrangement; rendering is a batch process with audition loops.
- not a stem-distribution service. stems are local working material (see §11).
- not auto-funny. a matcher that only optimizes fit will produce technically
  perfect, dead splices. humor/meaning is curated by oz; the engine's job is to
  surface candidates worth judging, fast, in context.
- not real-time (v0/v1). offline render + audition is fine; live performance
  mode is a possible later layer, not a v1 requirement.
- not a lyrics scraper of record. lyric text is an ingest input (provided,
  transcribed, or corrected by hand), not a publishing surface.

## 3. sibling idea — roland in the deep (kept, not the main system)

from oz's original typo: a cover of "rolling in the deep" made only with Roland
instruments whose names are letters-dash-numbers.

- qualifies: tb-303, tr-808, sh-101, d-50, vp-330, re-201.
- boss pedals match the pattern but don't say Roland — out.
- juno-106 / jupiter-8 are a loophole (word-dash-number, not letters-dash-number)
  unless the rule caps the letter part at 1–3 letters, which closes it. proposed
  rule: `^[a-z]{1,3}-[0-9]+$` and the badge must say Roland.
- role in this project: a sibling/test arrangement only. it can serve as a
  rights-clean host bed someday (a cover oz arranges himself), and it's a good
  joke that deserves its own track. it does not shape the engine's data model.
  no engine feature exists to serve it.

## 4. data model

oz's framing, adopted as law: **the stem is not the database unit, it's just the
binary representation.** stems are stored once; phrases are chopped sections
expressed as offsets within a stem; individual words are offsets too, associated
with specific artists and names. non-destructive, edl-style: nothing is ever cut
into a new audio file until render, and renders are reproducible from the edl.

hierarchy:

```
artist -> song -> stem (blob) -> phrase (offset range) -> word (offset range)
```

### 4.1 storage shape (proposed)

- sqlite database (`ransom.db`) for all records below. single-file, queryable,
  diffable-ish via dumps, no server. (open question §13.4 if oz wants the shared
  site-wide registry instead — pushback: local sqlite first, registry later;
  audio blobs don't belong in the hub registry anyway.)
- content-addressed blob store on disk: `blobs/<sha256>.<ext>` for source mixes,
  vocal stems, instrumental stems. a stem row points at a blob; identical audio
  ingested twice is stored once.
- audio never enters git. `.gitignore` covers blobs, renders, and the db's
  audio-adjacent exports. the repo holds code, spec, tests, and synthetic
  fixtures only.

### 4.2 records

all times are seconds (float) from the start of the referenced stem blob, plus
sample-accurate offsets derived at render from the blob's sample rate. all ids
are ulids (sortable, no coordination). every record carries `created_at`,
`source` (how it was made: ingest run id, manual edit, matcher proposal), and
`confidence` where a model produced it.

**artist**
- `id`, `name` (display), `aliases[]`
- `rights_class`: `own` (oz / collaborators who consented), `licensed`,
  `private_only` (default for commercial artists — see §11), `public_domain`
- `notes`

**song**
- `id`, `artist_id`, `title`, `album`, `year`
- `key` (tonic + mode, detected + correctable), `tempo_bpm`, `time_signature`
- `lyrics_text` (canonical lyric sheet as ingested/corrected), `lyrics_source`
- `rights_class` (inherits artist's, overridable per song)

**stem** (the blob reference — deliberately boring)
- `id`, `song_id`, `kind`: `vocal` | `instrumental` | `mix` | `backing_vocal` |
  `other:<label>`
- `blob_sha256`, `sample_rate`, `channels`, `duration_s`
- `separation`: `{method: demucs|suno_split|original|manual, model, version,
  params}` — provenance, because a better separator later should re-derive
  phrases, not orphan them
- `alignment_offset_s`: stem time zero vs mix time zero (separators usually
  preserve timing; record it anyway, don't assume)

**phrase** (the dialogue unit)
- `id`, `stem_id`, `song_id`, `artist_id` (denormalized for query speed)
- `start_s`, `end_s` — core range, the sung line
- `handle_pre_s`, `handle_post_s` — extra audio available before/after the core
  for crossfades and reverb tails (see §4.3). handles may overlap neighbors;
  that's fine, they're ranges, not cuts.
- `text` (the line as sung, normalized + raw), `word_ids[]` in order
- `section`: `verse|chorus|prechorus|bridge|intro|outro|hook|adlib|unknown`,
  `section_index` (which chorus), `line_index`
- prosody: `syllable_count`, `stress_pattern` (e.g. `01010`), `duration_s`,
  `onset_grid` (word onsets relative to phrase start, in beats of the source song)
- pitch: `f0_median_hz`, `f0_contour` (downsampled, e.g. 20 Hz, stored as blob
  or json), `pitch_range_semitones`, `key_degree_profile` (notes relative to
  song key — this is what makes transposition cost computable)
- energy: `rms_db`, `peak_db`, `energy_class`: `whisper|soft|mid|belt|scream`
  (model-proposed, oz-correctable)
- meaning: `embedding` (text embedding of the line, for semantic matching),
  `rhetorical_tags[]` (see §7.3 taxonomy; model-proposed, oz-correctable),
  `sentiment` (valence/arousal, optional v1)
- quality: `separation_quality` (bleed estimate), `alignment_confidence`,
  `usable`: bool + `unusable_reason` (oz can veto a phrase forever)
- `repeat_group_id`: same line sung again elsewhere in the song — instances are
  distinct rows (different performances), grouped for "give me another take of
  this line" queries.

**word** (the ransom unit)
- `id`, `phrase_id`, `stem_id`, `artist_id`
- `start_s`, `end_s`, `handle_pre_s`, `handle_post_s` (same handle logic, tighter)
- `text` (as sung), `lemma`, `phonemes` (arpabet or ipa — pick one, §13.5),
  `syllable_count`, `stress`
- `f0_median_hz`, `duration_s`, `rms_db`, `energy_class`
- `position_in_phrase`: `initial|medial|final|only` — a phrase-final word carries
  a falling tail and reverb; a phrase-initial word has a clean attack. ransom
  mode cares a lot about this.
- `boundary_confidence` from the aligner; low-confidence words are usable but
  flagged, and render trims get more conservative.

**host_slot** (analysis output, §6) — a replaceable region in a host song:
- `id`, `host_song_id`, `start_s`, `end_s`, `bar_start`, `beat_length`
- `original_phrase_id` (what the host singer sang there, if anything)
- `slot_kind`: `replace_line|answer_gap|overlay|intro|outro_tag|chop_grid`
- `target_key`, `target_tempo_bpm`, `chord_context[]` (chords under the slot)
- `syllable_budget` (min/max), `stress_template` (from the original line)
- `rhetorical_need`: what the previous host line sets up (§7.3), oz-editable

**edl / arrangement** (the renderable artifact)
- `id`, `title`, `host_song_id`, `created_by` (oz | matcher run id)
- `events[]`, each: `{slot_id | free_time_s, source_phrase_id | word_ids[],
  gain_db, pitch_shift_semitones, time_stretch_ratio, anchor: beat|onset|free,
  crossfade_pre_ms, crossfade_post_ms, reverb_send, verdict}` where verdict is
  oz's audition result (`approved|rejected|pending`) — rejected events stay in
  the edl as training data, muted, not deleted.
- `render_params`: loudness target, reverb profile, master chain id
- an edl + blob store fully determines the render. renders are cached by
  hash(edl + params + blob hashes).

**verdict** (curation data, §9)
- `id`, `edl_event_id` or `proposal_id`, `verdict`: `keep|kill|maybe`,
  `reason_tags[]` (`funny|meaning_flip|pitch_wrong|timing_wrong|timbre_clash|
  too_obvious|callback|...` — oz-editable vocabulary), `note`, `created_at`
- verdicts are first-class data, never overwritten; a changed mind is a new row.

### 4.3 handles and legato (the known hard part)

word boundaries from whisper are approximate, and sung words are legato:
consonants start during the previous vowel, reverb tails run under the next
word. a hard cut at the aligner's boundary will chop attacks or drag the
previous word's tail in.

so: core range is the aligner's best guess; handles are the negotiable margin.
at render, the renderer decides the actual cut inside the handle window using
local evidence (energy minimum, zero crossing, spectral change) and crossfades
5–40 ms. phrase splices get generous handles (breath in, tail out); word
splices get tight handles and accept some tail-drag as aesthetic — ransom notes
are supposed to sound cut out of magazines. the mismatch of timbre, reverb, and
era between adjacent words is kept, not smoothed away. pitch and timing align
to the host; everything else stays mismatched on purpose.

## 5. ingest pipeline

input: an audio file + (ideally) a lyric sheet. output: artist/song/stem/phrase/
word rows + blobs. every stage is re-runnable and records its method/version, so
a better model later upgrades records instead of forking them.

1. **register**: hash the file, store as `mix` blob, create song/artist rows
   (metadata from tags/filename, oz-correctable). dedupe by hash.
2. **separate**: demucs locally (weights already cached, runs offline — proven
   in the kinesys/lyric-video work) → `vocal` + `instrumental` stems. suno
   split-from-mix stems accepted as an alternative source when available
   (oz's own material). record model + params.
3. **transcribe/align**: whisper/whisperx on the vocal stem (proven route;
   stem-first timing is oz's standing roadmap from dec 9). if a lyric sheet is
   provided, force-align the sheet instead of trusting raw transcription —
   sheet wins on text, aligner wins on timing. word-level timestamps out.
4. **segment phrases**: group words into lines using lyric-sheet line breaks
   first, breath/silence gaps second, section structure third. a phrase should
   be one singable thought — roughly one lyric line. ad-libs and backing vocals
   get their own phrases tagged as such, not merged into the lead.
5. **analyze**: per phrase/word — f0 contour (pyin or crepe; §13.5), rms,
   energy class, syllables/stress (pronouncing dictionary + fallback), text
   embedding, rhetorical tags (llm-proposed against the §7.3 taxonomy, oz
   corrects). per song — key, tempo, beat grid, chord track (best effort;
   oz-correctable, and host analysis in §6 can override).
6. **quality gate**: separation bleed estimate, alignment confidence, clipped/
   silent phrase detection. low-quality phrases are marked, not deleted —
   a bleed-y phrase might still be the funniest option, oz decides.
7. **index**: sqlite fts over phrase/word text + lemma; embedding index for
   semantic phrase search; word-instance index by lemma for ransom mode.

corpus v1 (oz, dec 11, 2026 — ingest-first, before any hand-assembled track):
36 retention-pond tracks — all Glorb + Blorg (35) plus Kevin Gates "Fuk Em"
(the only Kevin Gates track in the pond). six Glorb-channel tracks are filed
in la.playa under other artist names (Mr Swags, Dankton, SpongeOpp,
NawnSense! - Topic), so the corpus manifest names tracks explicitly instead
of trusting the artist field — artist attribution in the pond is a suggestion,
not a key. rationale: rap is phrase-dense and diction-forward (easier first
alignment test than legato singing), Glorb/Blorg tracks already contain
multiple character voices in dialogue, phrases are short and quotable.
"Gary Hit'Em" has singing in it and is the designated first ingest / singing
test case. sung material generally is a later corpus expansion (oz's call);
until it lands, pitch-contour/repitch handling is only lightly exercised —
a known gap, recorded, not a surprise. later corpus, in rights order: oz's
own suno/archive material (rights-clean testbed, also the toy-tts sub-word
source), collaborators with consent, then commercial songs for private
generation only (§11). ingest reads files; it does not scrape the player.

batch shape: ingest is a queue, not a button. demucs on cpu is minutes per song
(take-44 separation was ~14 min); 36 songs is an overnight job, and the
pipeline must be resumable per stage. a database of everything is a database
you can't audition — corpus growth stays deliberate, artist by artist.

## 6. host-track slot analysis

the host is a song that stays musically intact. analysis produces slots:

- beat grid + bar lines (tempo map, not just bpm — hosts drift), key + chord
  track, section map.
- the host's own vocal phrases (ingested like any song) become candidate
  `replace_line` slots: each host line is a slot with a syllable budget and
  stress template taken from what the host singer actually sang.
- gaps between host lines become `answer_gap` slots — the intruder answers in
  the breath. this is the Adele/Thom shape: she sings, he replies.
- `chop_grid` slots: a rhythmic region (handclaps, stomps) where a phrase can
  be chopped to the grid — the floated "run run run" over Adele's claps.
- `outro_tag`: after the music stops, one tiny final line. ("i don't belong
  here." — the acceptance test ends on it.)
- density curve: slots carry a position-in-song, and arrangements declare a
  density plan (sparse early, intruder takes over late). the matcher respects
  the plan; it doesn't fill every slot it can.

slot analysis is model-proposed, oz-edited. oz can pin a slot ("this line is
untouchable"), force a slot ("something must answer here"), or hand-place an
event and let the matcher work around it. hand-placed events are anchors, not
suggestions.

## 7. matcher

input: a slot (or a ransom-mode sentence), a candidate pool (artists/songs/
phrases filtered by oz), constraints (density plan, repeat policy, rights class).
output: ranked proposals, each a complete edl event with render params already
computed (pitch shift, stretch ratio, gain) so audition is one click, in context,
over the host bed — never a dry phrase in isolation. a splice is only funny in
context; auditioning it dry is auditioning a different joke.

### 7.1 hard filters (fail = not proposed)

- rights class allowed for this arrangement's distribution intent (§11).
- pitch shift required ≤ limit (proposed ±4 semitones phrase mode, ±6 ransom;
  beyond that formants go chipmunk/demon — sometimes the joke, so it's a
  per-arrangement override, not a law).
- time-stretch ratio within limit (proposed 0.7–1.4 phrase mode; ransom words
  mostly unstretched, timing comes from placement).
- syllable count within slot budget (phrase mode; ±1 with stretch compensation).
- phrase not marked unusable; separation quality above floor (oz-set).

### 7.2 scoring (soft, weighted, weights are oz-tunable and learned from verdicts)

- **prosody fit**: stress pattern vs slot template, syllable count vs budget,
  onset-grid alignment after stretch. a line that lands its stressed syllables
  on the host's beats sounds inevitable; one that doesn't sounds pasted.
- **pitch cost**: semitones of shift required to sit in the host key/chord,
  plus contour fit — does the phrase's melodic shape agree with the chord
  context, or fight it? small shift + agreeing contour beats zero shift +
  clashing contour.
- **duration/stretch cost**: distance of stretch ratio from 1.0, weighted by
  phrase length (long phrases hide stretch better).
- **energy fit**: phrase energy class vs slot energy (a whispered answer to a
  belted line is either a failure or the whole joke — scoring proposes, oz
  disposes; energy mismatch gets a "contrast" bonus variant in the proposal
  set rather than being filtered out).
- **artist-jump / timbre**: in ransom mode, adjacent words from the same artist
  are penalized (the cut-out effect wants jumps), unless oz pins an artist.
  in phrase mode, intruder consistency is rewarded (Thom is a character, not
  a shuffle).
- **novelty/repeat policy**: same phrase reused across an arrangement is
  penalized unless it's a declared callback, in which case it's rewarded.
  callbacks are a first-class arrangement device: the intruder's line returning
  in a new context is where dialogue becomes structure.
- **taste prior**: learned from verdicts (§9) — per-artist, per-tag, per
  reason-tag weights. starts at zero; the matcher is dumb until oz has judged
  enough proposals. this is expected and fine.

proposal sets are deliberately diverse, not top-10-by-score (which would be ten
near-identical lines): e.g. best-fit, best-meaning-flip, wild-card/contrast,
callback candidate. oz auditions a spread, verdicts teach the weights.

### 7.3 meaning / rhetorical role

the layer that makes this dialogue instead of collision. each phrase gets
rhetorical tags from a small taxonomy (v0 proposal, oz owns the vocabulary):

`accusation, confession, denial, plea, boast, threat, dismissal, lament,
question, answer, agreement, contradiction, non_sequitur, self_deprecation,
romantic_claim, breakup_line, apology, command, observation`

matching is relational, not absolute: a slot knows the host line before it
("we could have had it all" — romantic_claim/lament) and the rhetorical need
oz declares (contradiction + self_deprecation → "but i'm a creep"). scoring
combines: tag-pair compatibility (need vs candidate tags), text-embedding
similarity/contrast to the preceding line (related-but-opposed beats unrelated),
and lexical hooks (shared words/images — "deep"/"drown", fire, running — the
echo that makes a splice feel written rather than found).

sentence-finished-wrong is a special matcher mode: host phrase truncated at a
word boundary, intruder phrase/words complete the syntax with a derailed
meaning. needs phrase records that know their internal word boundaries (they
do) and a grammar check that the join is syntactically plausible (llm-judged,
oz-verdicted).

honest limit, stated in the spec so nobody's surprised later: the matcher can
rank relatedness and fit; it cannot rank funny. funny emerges in audition.
anyone selling auto-funny is selling the technically-perfect-dead splice.

## 8. renderer

input: edl + blobs. output: wav (and mp3/aac derivatives), plus a render report
(per-event applied shift/stretch/gain, cut points chosen inside handles,
warnings). deterministic: same edl + same blobs + same params = same audio,
bit-for-bit where the dsp allows.

per event:
1. extract core+handles from the stem blob (sample-accurate).
2. choose actual cut points inside handles (energy minimum / spectral change /
   zero crossing), unless oz pinned them in the edl.
3. time-stretch to the slot's beat length, anchored so stressed onsets land on
   host beats (anchor modes: `beat` — stretch whole phrase to grid; `onset` —
   align first stressed onset, let the tail fall where it falls; `free` —
   ransom mode, place and go). stretch/pitch engine: rubber band library is
   the quality candidate; ffmpeg `atempo`/`asetrate` and librosa phase vocoder
   are fallbacks. (§13.5 — pick by ear test on the acceptance case, not by
   spec argument.)
4. repitch by the event's semitone shift, formant handling per engine; large
   shifts keep formant shift as aesthetic unless oz asks otherwise.
5. loudness-match to host vocal reference (integrated + short-term), gain from
   edl applied on top. intruder slightly under host by default — he's in her
   song, not co-lead — oz-adjustable per event.
6. reverb placement: send to a shared space matched roughly to the host's
   (estimated or oz-picked preset), so the intruder sounds in the room but not
   of it. ransom mode: per-word original reverb stays (cut-out aesthetic),
   shared send at zero by default.
7. crossfades at joins (5–40 ms, equal-power), ducking host bed under intruder
   events by a few db where the host vocal was removed (the hole where Adele
   was is audible if you don't manage it).
8. host vocal removal for `replace_line` slots: render from the host
   instrumental stem, not by muting the mix. where separation bleed leaves
   Adele ghosting under Thom, that's a quality-gate fact to surface, not hide.

chop_grid events: phrase sliced at word/syllable onsets, slices quantized to
the host grid (handclaps), pitch optionally flattened to one note — the
"run run run" treatment.

mixdown: host bed + events, loudness-normalized master, true-peak ceiling.
every render is cached and named by edl hash; audition renders are short
(slot ± context bars), full renders on demand.

## 9. curation loop (arguably the real product)

the loop: matcher proposes a diverse set → oz auditions in context (phone-width
ui, one tap keep/kill/maybe, reason tags optional but one tap each) → verdicts
update taste weights and phrase/tag priors → next proposal set is better aimed.

- audition ui requirements (mobile-first, per standing rule): play slot in
  context, loop it, swap candidate without losing place, keep/kill/maybe,
  reason chips, free-text note by voice or type. keyboard on desktop.
- verdicts are data (§4.2), exported with the db; taste model is deliberately
  simple at first (weighted tag/artist/reason counts feeding §7.2 weights) —
  no black box oz can't inspect and override. weights are visible and editable.
- rejection reasons are the training signal that matters: "pitch_wrong" teaches
  the pitch-cost weight; "too_obvious" teaches novelty; "meaning_flip" keeps
  teach the rhetorical layer. a kill with no reason still counts, just less.
- the loop must be fast enough to judge 50 proposals in a sitting without
  fatigue becoming the taste model. if auditioning is tedious, the product is
  tedious, whatever the matcher does.

## 10. the four modes

one database, four instruments:

**phrase mode (dialogue mashups).** host song + intruder(s). slots, density
plan, callbacks, rhetorical matching, continuity of character. output is a
track. the acceptance test (§12) is phrase mode.

**ransom mode (word-by-word sentences).** type a sentence; the engine assembles
it word by word from different singers, pitch/timing aligned to a chosen grid
(a host bed, a metronome, or free rhythm), timbre/reverb/era mismatch kept.
per word, instances are ranked by pitch fit, duration, energy, position-in-
phrase, and artist-jump from neighbors; oz can pin a word to an artist ("this
'creep' must be Thom") or re-roll a single word without redoing the sentence.
missing words: nearest phonetic substitute proposed and flagged, never silently
synthesized. output is a clip, a track intro, a tag — or a whole verse if oz
is feeling unhinged, which is a supported use case.

**toy tts mode (oz, dec 11, 2026).** ransom mode already is concatenative
unit-selection text-to-speech — the pre-neural tts architecture — with singers
instead of a voice actor and the seams kept audible on purpose. toy mode makes
that explicit and playable:

- type text, hear it performed. word-level units from any rights class the
  arrangement allows; sub-word (syllable/phoneme) units only from `own`
  material (§2), which is what lets it say words nobody sang without
  ventriloquizing a commercial artist. sub-word units are word records'
  children: offset ranges inside word ranges, same blob, same handles logic,
  tighter.
- singing tts: words placed on a host grid/key and repitched to a melody —
  type a sentence, pick a bed, it gets performed on pitch. falls out of the
  renderer; no other tts toy does this.
- expose the machinery: show which singer each word came from as it plays,
  re-roll a single word, sliders for seam audibility / pitch correction /
  artist-jump. the cut-out aesthetic is the interface. a toy that tries to
  sound smooth loses to every neural tts; a toy that sounds like a ransom
  note wins its own category.
- chorus mode: same word, several singers stacked slightly off-grid.
  probably horrible, possibly great.
- guardrail: the toy is a third face on the database, cheap once ransom mode
  exists. it does not drive ingest decisions; phrase dialogue is the
  load-bearing idea and stays first in the build order's priorities.

**scramble suit mode (oz, dec 11, 2026).** the scramble suit from A Scanner
Darkly, for voice: a voice-to-voice model that scrambles the speaker through
a database of several different voices for anonymization. content analysis
can still identify the speaker by what they say (conceded up front); voice
fingerprinting should not be able to. design law, oz's words: **the output
is identifiable as scrambled — that is the desired aesthetic.** overt
anonymization, like the suit itself: nobody mistakes it for a face, everyone
knows the person inside is deliberately unidentifiable. the scramble is the
signal, and the aesthetic is the disclosure — a voice that's obviously
scrambled can't be mistaken for a real person saying things.

mechanics (oz's preference: conversion, not concatenative re-performance;
averaging/stacking, not displacement through voices one at a time):

- **embedding averaging (the identity blur).** at any moment the target voice
  is a weighted mixture of donor speaker embeddings, weights on a simplex,
  drifting via random walk, entropy kept high so no donor ever dominates.
  the voice is always between people; displacement would give an attacker
  clean segments to cluster, averaging denies them a segment that belongs
  to anyone. averaged embeddings land in a plausible-but-generic region of
  voice space — a face that's everyone's average is no one's. that
  centroid texture is the suit's recognizable signature, kept audible.
- **audio stacking (the chorus shimmer).** sometimes render two or three
  conversions with different mixture weights and mix them, micro-offset in
  time/pitch: actual multiple throats at once, formants disagreeing.
  sparingly it's uncanny in the right way; constantly it's a choir and
  intelligibility tanks. stack probability/depth are parameters, optionally
  swelling on stressed syllables so emphasis multiplies the speaker.
- **donor pool**: synthetic composite identities or consenting voices, not
  recognizable commercial singers. scrambling through celebrities makes the
  donors identifiable and drags the rights problem back in; the suit is a
  blur of generic features, not a slideshow of famous faces. the phrase/word
  database supplies donor material only where rights class allows; a
  dedicated donor-embedding pool is its own record type when this is built.
- **leakage channels, named**: prosody (rhythm, pause placement, emphasis),
  accent/cadence, breath pattern, and conversion residue (source timbre a
  speaker-verification model can find). prosody perturbation is a parameter,
  not an afterthought.
- **measurable claims, not vibes**: speaker-verification equal error rate
  against the source (want: chance), intelligibility via asr word error
  rate (want: low — intelligibility is the floor, weird above it is the
  point), emotion/prosody retention (want: some, below identifying amounts).
  the design's center of gravity is the maximum mixture entropy before asr
  error climbs. "true anonymization" is not claimed until those numbers
  exist.
- **parameters exposed**: pool size, mixture entropy, drift rate, stack
  probability, stack depth, prosody perturbation. a suit with knobs.
- concatenative scramble (transcribe + re-perform via ransom/toy units) is
  the documented alternative: stronger signal-level anonymization, weaker
  prosody. not the chosen route; revisit only if conversion leakage fails
  the verification test.

shared: ingest, records, renderer, verdicts. a word kept in ransom or toy mode
teaches the same taste model as a phrase kept in phrase mode. scramble mode
shares the donor/database layer and the audition loop, not the matcher.

## 11. rights / distribution boundaries

stated plainly so the design never drifts into pretending otherwise:

- commercial artists' stems are `private_only` by default. private generation
  for oz's own listening/experimentation is the design center; publishing a
  render containing Adele's and Radiohead's actual vocal performances is a
  different act with real rights holders, and the engine must not make it the
  path of least resistance.
- the repo contains no audio, no stems, no lyric sheets of commercial songs.
  code + spec + synthetic fixtures only. the database and blobs live outside
  git, on oz's machines.
- distribution intent is declared per arrangement (`private|share_private|
  publish`) and the matcher hard-filters by rights class against it. an
  arrangement marked `publish` can only draw from `own|licensed|public_domain`
  material — which is exactly why oz's own archive is the testbed: publishable
  ransom notes from his own catalog are possible on day one.
- sharing a private render with a friend is oz's call, made outside the tool;
  the tool's job is to label what a render contains (event list = full sample
  clearance manifest, generated automatically from the edl) so the call is
  informed. that manifest is also what a clearance request would need if one
  ever happened.
- this section is a design boundary, not legal advice. if a render ever goes
  public beyond oz's own material, that's a conversation before it's an upload.

## 12. acceptance test — rolling in the creep

the track that started it is the test case. it passes when oz says it lands;
the spec's job is to make "lands" checkable:

- host: "rolling in the deep" — musically intact, Adele singing her parts
  normally except replaced lines. intruder: "creep" vocal stem, Thom as
  respondent, not co-lead. density grows across the song.
- thesis exchange present and intelligible: "we could have had it all" →
  "but i'm a creep", spliced on Adele's grid (her beat, her key), not Creep's.
- at least three further intruder lines, each changing the meaning of the Adele
  line before it (oz-verdicted `meaning_flip`), no intruder line that is merely
  present.
- bridge experiment attempted: "she's running out again / run run run" chopped
  to the handclaps (chop_grid). attempted and judged; keeping it is oz's call.
- final tiny "i don't belong here" after the music stops (outro_tag).
- technical gates: no splice audibly off-grid by more than ~30 ms against the
  host beat; pitch shift per event within §7.1 limits or explicitly overridden;
  loudness consistent enough that no event jumps out as pasted (oz's ear is the
  meter; the render report is the evidence).
- the whole track reproducible from its edl + blobs; every event's verdict
  recorded, including the killed candidates that taught the matcher something.
- ci-safe stand-in: the test suite runs the same pipeline shape on synthetic/
  own-material fixtures (oz's archive phrases over an oz host), because the
  acceptance track itself can never be a repo fixture (§11). tests live in the
  repo, per standing rule; verification claims cite the suite.

## 13. open questions for oz

listed here, asked one at a time in chat (standing rule). order is roughly
load-bearing-first.

1. ~~first audible milestone~~ **resolved (oz, dec 11, 2026): ingest-first.**
   corpus v1 is the 36-track pond set in §5; the thesis exchange comes after
   the database exists. tacitus argued hand-assembled-first; oz chose
   otherwise, and the spec follows oz.
2. **name**: "audio ransom note" is the working title and repo name. keep, or
   does the instrument want its own name (the modes suggest something like
   "intruder" / "respondent")? renaming later is cheap now, annoying later.
3. ~~corpus v1~~ **resolved (oz, dec 11, 2026):** all Glorb + Blorg + Kevin
   Gates "Fuk Em" from retention-pond, 36 tracks (§5). sung tracks later.
4. **storage**: local sqlite + blob dir (proposed) vs the site-wide registry/
   ssr direction from dec 11. pushback above stands: blobs and audition latency
   argue local-first; a read-only web face can come later.
5. **dsp picks by ear, not spec**: stretch/pitch engine (rubber band vs ffmpeg
   vs librosa), f0 tracker (pyin vs crepe), phoneme set (arpabet vs ipa).
   proposal: build the acceptance exchange three ways, oz picks blind-ish.
6. **audition surface**: phone web ui on the preview host (standing pattern),
   or desktop-first with phone as remote? mobile-first is the standing rule;
   confirm it holds for an audition tool oz might use at a desk with headphones.
7. **ransom-mode rhythm**: words on a host grid, on a metronome, or free
   (speech-like timing from word durations)? probably all three eventually;
   which one is v1?
8. **density/character controls**: how much arrangement-level direction does oz
   want to declare up front (density curve, intruder arc, callback policy) vs
   discover through verdicts? too much declaration is homework; too little is
   shuffle.

## 14. build order (proposed, not authorized)

nothing here starts until oz says so; this is the shape if he does.

1. repo + spec + synthetic fixtures + tests skeleton. (this document)
2. ingest corpus v1 (36 pond tracks, Gary Hit'Em first) → phrase/word rows,
   queryable. this is the first milestone (oz, dec 11, 2026).
3. renderer v0: one hand-written edl over the ingested corpus, three dsp
   engines; thesis exchange once Adele/Creep are ingested as a later corpus.
4. slot analysis on the host; matcher v0 (hard filters + prosody/pitch/duration
   scoring, no meaning layer); audition ui minimal.
5. verdicts + taste weights; rhetorical tags + meaning scoring.
6. ransom mode, then toy tts mode, on the same database.
7. scramble suit mode (needs a voice-conversion model + donor pool; the
   verification/intelligibility test suite is built with it, not after it).
8. corpus growth, callbacks, chop_grid, sentence-finished-wrong.

each step ships with tests in the repo and documentation as a first-class
citizen (standing rules, dec 11). mobile interface early. git from the start,
commits per substantial change.
