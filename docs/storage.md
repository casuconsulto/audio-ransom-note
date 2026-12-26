# stem storage — mp3, not wav

oz, dec 14 2026: "you're putting the stems up there as wavs? just
have them be mp3s. you're already downloading highly compressed audio
streams anyway, why convert a compressed audio stream to a fatter
version of itself?" and: 128kbps mp3 is fine for stems.

## shape

- **mix stem**: the acquired mp3, stored as-is (content-addressed
  blob, `blobs/<sha256>.mp3`).
- **separation:none vocal stem** (spoken word, clean source): points
  at the *mix blob itself*. no second copy. `separation_json` carries
  `{"method": "none", "storage": "mix-blob"}`.
- **demucs vocal/instrumental stems**: encoded **128kbps mp3**
  (libmp3lame) at ingest, `separation_json` carries
  `"storage": "mp3-128k"`. demucs still outputs wav into `work/`;
  that dir is deleted once the mp3 stems are in the blob store.
- everything downstream (transcribe worker, segment analysis,
  renderer/say, web service) decodes blobs through ffmpeg, so
  container doesn't matter to them. word/phrase offsets are seconds
  into the stem.

## why offsets don't shift

mp3 encoding normally adds encoder delay + end padding (~1105
samples). libmp3lame writes gapless metadata (exact original length
+ delay) and ffmpeg's decoder trims both. verified dec 14 2026:
impulse at exactly 1.000s/2.000s in a 3s wav, encoded 128k, decoded
via ffmpeg — peak at offset 0 samples, total length exact.
`tests/test_storage.py` keeps this honest.

## numbers (dec 14 2026, before migration)

240 wav stems = 9.06gb of a 9.1gb blob store (~1411kbps), from mixes
averaging ~163kbps. box had 2.9gb free of 24gb; the shuffled queue
(~53h pending) would have filled it within about a day. after
migration the same stems are ~0.72gb of mp3 + 4 separation:none
stems deduped away entirely. `work/demucs` + `work/noseparation`
held another 8.6gb of redundant wav copies on the vm.

## migration / sync

`tools/migrate_stems_mp3.py` — idempotent, stem ids unchanged
(phrase/word rows untouched), duration-verified per stem,
`--exclude-external-id` skips an in-flight ingest running old code.
`tools/sync-corpus.sh` rsyncs blobs with `--delete` (vm store is
canonical) so migrated-away wavs actually leave the box.

## la.playa alignment (wave4 add-on, 2026-12-25)

ransom flipped to ec2 in wave3b (db 339mb, blobs 603 files /
6,065,491,288b) and la.playa media already lives on the same box
(`~/music-audio`, 14.1gb, served as audio.casuconsulto.click), so
the corpus copy was audited for duplication against the player
library. result: the corpus mostly does **not** duplicate la.playa.

audit (`tools/blob_alignment.py audit`, manifest in
`docs/blob-alignment-manifest.json`, ec2 2026-12-25):

- 12 of 603 blobs (43,671,900b, 0.72%) exist byte-identical in
  `music-audio/youtube/` — all mix stems. those 12 now symlink
  `blobs/<sha256>.mp3` -> the la.playa file and the duplicate copy
  is deleted. every reader opens blobs by path, so this is
  transparent; seeded say (seed 343), 12 host-bed renders over the
  aligned mixes, and the coverage payload hashed byte-identical
  before/after. blobs du 6,065,491,288 -> 6,021,820,237b.
  preview shares prod blobs by symlink, so both envs aligned at
  once. no code deploy, no tenant restart.
- 112 songs exist in la.playa but the ransom mix bytes differ
  (1,141,444,752b of mixes: re-encodes, different bitrate, some
  truncated ingest downloads). word/phrase offsets and renders are
  defined against the ransom bytes; pointing at the la.playa file
  would change renders, so these do not align.
- 185 songs are absent from la.playa entirely (3,675,761,668b of
  mixes, mostly spoken-word lectures whose vocal stem is the mix).
- demucs vocal/instrumental stems (294 blobs, 1,204,612,968b) are
  derived corpus, never player library material.

dropping the remaining corpus copy is therefore not dedup: it
would mean ingesting 185 ransom-only songs into the la.playa
library (and stems would still live apart), or re-deriving
stems/transcripts/offsets against la.playa bytes for the 112
differing songs. both are oz calls, neither is staged here.
"everything on ec2" is also not yet literal: tunes shell,
player-prod, and player preview still sit on cloudzy
(switch=preview); the aligned subset does not depend on them.

coupling note: the 12 symlinks name files under
`music-audio/youtube/`. renaming or deleting one there breaks
that song's mix stem (host-bed renders only; say/coverage use
vocal stems and are unaffected). `tools/blob_alignment.py check`
names dangling/drifted links; rollback is the manifest plus the
vm corpus copy (all 12 verified hash-identical there), via
`blob_alignment.py rollback` with a snapshot dir refilled from
the vm. the ec2 rollback snapshot was deleted after proof;
manifest + before/after proof jsons remain in
`~/backups/ransom-wave4-align-rollback/` on ec2.

`tools/sync-corpus.sh` predates the flip (targets cloudzy,
rsync `--delete`): do not point it at the ec2 corpus — it would
replace the alignment symlinks with copies and push a stale db
over the canonical one.
