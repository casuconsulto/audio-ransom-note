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
