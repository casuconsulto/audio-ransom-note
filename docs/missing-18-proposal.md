# missing-18 proposal — core-english probe gaps

status, dec 21, 2026: resolved without acquisition. coverage rechecked against the current corpus: core-english probe 416/416, missing none; all 18 words below arrived via the later spoken/youtube-voices waves. thinnest instances: refrigerator 1, photosynthesis 2, thirsty 3. no manifest needed for the probe; this document stays as the historical proposal.

dec 14, 2026. proposal only: nothing acquired or ingested. oz picks before any manifest.

context: after the lexicon wave the corpus sits at 5,585 unique words, core-english probe 398/416 = 95.7%. the 18 missing: allow, area, banana, consider, continue, education, false, government, issue, lunch, market, offer, parent, photosynthesis, program, refrigerator, thirsty, ugly.

## tokenizer constraint (checked in `ransom_note/say.py`)

lookup normalization is lowercase, curly apostrophes folded, surrounding punctuation stripped, hyphens split, apostrophe-insensitive fallback ("dont" finds "don't"). **no stemming** — "loved" does not find "love", and plurals/variants do not count. every candidate below was verified to contain the exact singular form in the sung/spoken text, not just the title. two famous traps fail this test and are listed under rejected.

## ranked shortlist — 15 tracks covering all 18

three tracks cover two words each. ranking weighs: multi-word coverage, instance count (more instances = better odds whisper lands one clean), diction clarity, voice recognizability, genre spread.

| # | track | words | duration | whisper risk | evidence |
|---|-------|-------|----------|--------------|----------|
| 1 | Jay-Z — "Public Service Announcement (Interlude)" | **allow, program** | 2:53 | low — crisp rap diction; single instance of each | "Allow me to re-introduce myself" … "back to our regular scheduled program" ([lyrics](https://www.shazam.com/song/1422639155/public-service-announcement-interlude), [length](https://en.wikipedia.org/wiki/Public_Service_Announcement_(song))) |
| 2 | Buju Banton — "Single Parent" | **consider, parent** | 4:05 | medium — dancehall patois in verses, but both target lines are in the clear sung hook; parent repeats ~6×, consider once at 0:16 | "Consider, how she make it to the end of the day … as a single parent life ain't easy" ([lyrics](https://www.shazam.com/song/309138689/single-parent), [length](https://www.elyrics.net/read/b/buju-banton-lyrics/single-parent-lyrics.html)) |
| 3 | Tom Chapin — "Farmer's Market Good" | **lunch, market** | 3:17 | low — children's folk, enunciated for kids; market ~8×, lunch 2× | "at the Farmer's Market close to home … good for your breakfast, good for your lunch" ([official lyrics](https://www.tomchapin.com/docs/lfmg.html), [length](https://www.deezer.com/us/artist/414946)) |
| 4 | They Might Be Giants — "Photosynthesis" | **photosynthesis** | 1:59 | low — the word is the chorus, ~15 instances, sung plainly | "Photosynthesis does not involve a camera" ([lyrics](https://tmbw.net/wiki/Lyrics:Photosynthesis), [length](https://tmbw.net/wiki/Photosynthesis)) |
| 5 | Pink Floyd — "Another Brick in the Wall, Part 2" | **education** | 3:59 album / 3:11 single | low-medium — first pass is Waters/Gilmour solo and clear; second pass is the schoolchildren's choir (gang vocal, attribution blur) | "We don't need no education" ×2 passes ([lyrics + length](https://thebandindex.com/band/pink-floyd/pink-floyd_9th_album)) |
| 6 | Ludacris ft. Nate Dogg — "Area Codes" | **area** | 5:03 album | low — Nate Dogg's sung chorus repeats "area" dozens of times, very clear | "in different area codes (area), area codes (codes)" ([lyrics](https://www.shazam.com/song/1440920546/area-codes-feat-nate-dogg), [length](https://en.wikipedia.org/wiki/Area_Codes_(Ludacris_song))) |
| 7 | Harry Belafonte — "Day-O (The Banana Boat Song)" | **banana** | 3:02 | low-medium — lead lines clear and singular "banana" throughout; call-and-response backing on some lines | "stack banana till de morning come … tally me banana" ([lyrics](https://www.elyrics.net/read/h/harry-belafonte-lyrics/day,,o-(the-banana-boat-song)-lyrics.html), [length](http://en.wikipedia.org/wiki/Calypso_(album))) |
| 8 | Dead Kennedys — "Government Flu" | **government** | 2:04 | medium — fast punk, but the refrain is shouted plainly ~6×; Biafra voice already in corpus | "the government flu" refrain ([lyrics](https://www.shazam.com/song/1761336622/government-flu), [length](https://www.elyrics.net/read/d/dead-kennedys-lyrics/government-flu-lyrics.html)) |
| 9 | Bubba Sparxxx ft. Timbaland — "Ugly" | **ugly** | 4:25 | low-medium — chorus chant stretches the vowel ("uglyyyyy"), but verse instances are clean | "now it's gettin' ugly" ([lyrics + length](https://www.elyrics.net/read/b/bubba-sparxxx-lyrics/ugly-lyrics.html)) |
| 10 | Curtis Mayfield — "Keep On Keeping On" | **continue** | 5:08 | medium — falsetto soul, legato; two instances in one line | "Continue to give, continue to live" ([lyrics](https://www.shazam.com/song/20003492/keep-on-keeping-on), [length](https://www.elyrics.net/read/c/curtis-mayfield-lyrics/keep-on-keeping-on-lyrics.html)) |
| 11 | The Smiths — "Last Night I Dreamt That Somebody Loved Me" | **false** | 5:04 album / 3:11 single edit | low for the word (Morrissey enunciates, 2 instances); album version has a ~1:55 crowd-noise/piano intro — whisper hallucination bait, prefer the single edit | "just another false alarm" ×2 ([lyrics + lengths](https://www.morrissey-solo.com/wiki/Last_Night_I_Dreamt_That_Somebody_Loved_Me_(single))) |
| 12 | Eels — "What I Have to Offer" | **offer** | 2:41 | low — deadpan, conversational, title line opens all three verses | "What I have to offer, well, there's a lot" ([lyrics + length](http://www.elyrics.net/read/e/eels-lyrics/what-i-have-to-offer-lyrics.html)) |
| 13 | Taylor Swift — "All Too Well" (2012 album version) | **refrigerator** | 5:29 | low diction risk, but a single instance in a long track; avoid the 10-minute version (same line, double the ingest) | "dancing 'round the kitchen in the refrigerator light" ([lyrics + length](https://www.elyrics.net/read/t/taylor-swift-lyrics/all-too-well-lyrics.html)) |
| 14 | Daya — "Thirsty" | **thirsty** | 3:23 | medium — pop chorus stretches vowels ("thirsty-ay-ay"), but the post-chorus spells it and says it plainly several times | "boy you're too thirsty for me … you thirsty" ([lyrics + length](http://www.elyrics.net/read/d/daya-lyrics/thirsty-lyrics.html)) |
| 15 | flora cash — "i miss you" | **issue** | unverified (~3–4 min single) | medium-high — hushed indie duet, breathy delivery; weakest slot on the list (see below) | "and it's an issue … I guess the issue is" ([lyrics](https://www.shazam.com:443/song/1807335306/i-miss-you)) |

genre spread across the 15: hip-hop ×3 (Jay-Z, Ludacris, Bubba), reggae/dancehall, children's folk, children's science-pop, prog rock, calypso, punk, soul, indie rock ×2 (Smiths, Eels), country-pop ballad, teen pop, hushed indie. no two adjacent picks sound alike, which is the point of the corpus.

## the watts alternative (continue + government, one track)

Alan Watts, "The Nature of Consciousness (Part 1)" — a single ~61-minute lecture contains **government** ("the form of government was monarchical", ~06:05), **continue** ("continue to support them"), and **consider** ("Consider the world as a drama", ~41 min) — full timestamped transcript at [organism.earth](https://www.organism.earth/library/document/out-of-your-mind-1). clean spoken diction, separation skippable like the other watts lectures. taking it replaces Curtis Mayfield + Dead Kennedys (15 tracks → 14) and makes consider redundant with Buju. tradeoff: watts is already one of the biggest voices in the corpus, and a 61-minute ingest for two probe words is only worth it if oz wants the lecture in anyway for its general vocabulary yield — which, given watts' exclusive-word rate so far, it probably is. recommendation: take the musical pair for genre spread, add the lecture only if oz wants more watts on its own merits.

## weak slots, flagged honestly

- **issue** is the weakest. most songs with the exact singular are mumble/autotune rap or obscure; Julia Michaels' "Issues" is plural-only and doesn't count. flora cash is verified and repeated in the chorus, but the delivery is breathy and the artist isn't a recognizable voice. if oz would rather wait for a better issue than ingest a hushed indie track for one word, that's defensible — it would leave the probe at 415/416.
- **refrigerator** has exactly one instance in the pick, 5:29 in. diction is clear so whisper should land it, but there's no second chance in the track.
- **allow / program / consider** are single-instance words in their picks too, but all three are delivered crisply at phrase starts, which whisper handles well.
- **thirsty** leans on the plainly-sung post-chorus instances; the stretched chorus instances may transcribe as variants and simply not count, which is fine.

## rejected / traps

- Frank Turner — "Photosynthesis": title only. the sung word is "photosynthesize/photosynthesise" ([lyrics](https://www.shazam.com/song/1440909447/photosynthesis-songbook-version)). does not count.
- Luke Combs — "Refrigerator Door": sings the clipped "'frigerator door" every time ([lyrics](https://www.shazam.com/song/1510448695/refrigerator-door)). whisper will almost certainly not produce the full form. does not count.
- Lil Darkie — "banana pie" ([lyrics](http://shazam.com/song/1715908898/banana-pie)): verified, "banana" repeated, and it fits the in-flight darkie wave — held as the banana alternate if oz prefers darkie over Belafonte. Belafonte ranked higher for genre spread and voice recognition; darkie's voice is already arriving via the 8-track selection.
- Oliver! — "Consider Yourself": consider ~15×, but company/gang choruses and cockney delivery make it worse than Buju's double-duty pick.
- Bob Dylan — "False Prophet": "I ain't no false prophet" ×3, but 2020 gravel voice at ~6 minutes loses to Morrissey's diction.
- Adam Sandler — "Lunch Lady Land": lunch covered already by Chapin with market attached; comedy album version is the clean one if oz wants it anyway.

## decision needed

oz picks: (a) the 15 as ranked, (b) swaps from the alternates (darkie for Belafonte, watts lecture for Curtis+Dead Kennedys), (c) drop issue and sit at 415/416. nothing gets acquired until he calls it.
