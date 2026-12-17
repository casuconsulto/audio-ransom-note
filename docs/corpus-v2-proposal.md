# corpus v2 proposal — genre grid × coverage (draft for oz's veto)

spine (oz, dec 12 2026): 1+2 — genre grid as structure, vocabulary
coverage as tiebreaker inside each cell. all commercial material
private_only; acquisition via retention-pond; nothing downloads until
oz approves the list.

selection rules inside a cell:
- voice instantly recognizable (phrase-dialogue intruder identity)
- diction clear enough for whisper word boundaries (coverage)
- at least one track with dense, common-word lyrics
- avoid heavy autotune / stacked gang vocals where possible (separation)
- 2-3 voices per cell, 2-4 tracks per voice

## grid (candidate voices — veto/add freely)

- soul / r&b: Aretha Franklin, Marvin Gaye, Al Green
- classic country: Johnny Cash, Dolly Parton, Hank Williams
- folk / singer-songwriter: Bob Dylan, Joni Mitchell, Leonard Cohen
- rock: Freddie Mercury (Queen), Robert Plant (Led Zeppelin), David Bowie;
  Tom Waits, Rain Dogs era (oz, dec 12 2026 — addendum after first wave
  started; gravel voice, diction will be the question)
- punk: Joe Strummer (The Clash), Kathleen Hanna (Bikini Kill), Iggy Pop
- metal: Bruce Dickinson (Iron Maiden), Rob Halford (Judas Priest), Ronnie James Dio
- blues: Muddy Waters, Howlin' Wolf, Etta James
- jazz vocal: Ella Fitzgerald, Louis Armstrong, Nina Simone
- pop female: Adele (acceptance-test host), Madonna, Beyoncé
- pop male: Michael Jackson, Prince, George Michael
- hip-hop (non-meme): Rakim, Missy Elliott, Kendrick Lamar;
  Tommy Wright III (oz, dec 12 2026 — replaced Freddie Dredd same day;
  Memphis underground corner) + Diggy Graves (phonk/horrorcore; heavy
  processing on some tracks may fight separation/whisper, pick cleaner cuts)
- reggae / dub vocal: Bob Marley, Lee "Scratch" Perry (spoken/toast),
  Toots & the Maytals (oz, dec 12 2026 — must-have)
- electronic / synth vocal: Kraftwerk (vocoder), Björk, Daft Punk (vocoder)
- opera / classical: Luciano Pavarotti, Maria Callas
- spoken word / narration: a public-domain audiobook narrator (LibriVox),
  a standup comedian, a newsreader — cleanest word boundaries, biggest
  common-word yield; rights-clean if public domain.
  Alan Watts + Jello Biafra spoken word (oz, dec 12 2026 — must-haves,
  private_only). Watts especially: hours of clear, slow, common-word
  speech — coverage gold, and the funniest possible intruder voice.
- children's / novelty: deliberately weird cell, oz's call

## acceptance-test pair (already in spec)
Adele "Rolling in the Deep" (host) + Radiohead "Creep" (intruder) —
ingest these first regardless of grid order; they unlock §12.

## size + cost estimate
~16 cells × ~2.5 voices × ~3 tracks ≈ 120 tracks worst case; a first
wave of 1 voice/cell × 3 tracks ≈ 48 tracks. measured ingest on a quiet
vm ≈ 3-8 min/track → first wave ≈ 4-6h wall with watchdog resumes.
coverage probe re-run after each wave; target: core-english >90%,
singletons down as common words gain instances.

## open questions for oz
1. first wave 48, or full grid ~120 in one go?
2. spoken-word cell: public-domain narrator (rights-clean) vs recognizable
   voices (private_only)?
3. any voices that are must-haves / hard vetoes?
4. your own catalogue as tier 3 now, or after the grid?

## backlog
- mcp interface for the driver/corpus (oz, dec 12 2026, "at some point"):
  expose say/coverage/phrase+word search/render as tools, likely as a
  module on casu-mcp (mcp.casuconsulto.click) alongside tasks/cads/la.playa.
  not started; web ui + corpus v2 first.

## first wave outcome (dec 12 2026, oz: "OK go")

wave size: smaller reversible option chosen (oz didn't pick) — 54 tracks,
~1 voice/cell x 2-3 tracks, must-haves included (their cells carry 2
voices), acceptance pair first. manifest corpus-v2.json, picks in
tools/corpus_v2_picks.py, resolved ids explicit, all private_only.
voices: Adele + Radiohead (acceptance), Aretha Franklin, Johnny Cash,
Bob Dylan, David Bowie, The Clash, Dio, Etta James, Nina Simone, Madonna,
Prince, Rakim, Tommy Wright III, Diggy Graves, Bob Marley,
Toots & the Maytals, Björk, Luciano Pavarotti, Alan Watts, Jello Biafra.
long spoken sources (>10 min) acquired as first-8-minutes excerpts.
acquisition via yt-dlp on vm egress (retention-pond mechanism; pond queue
itself was busy with the rucka drain and was not piled onto).
