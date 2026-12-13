#!/bin/bash
# lexicon wave chain (oz approved dec 13 2026): waits for the ingest
# queue ahead of it (waits/darkie/watts) to clear, then acquire +
# ingest corpus-v2-lexicon.json (both resumable), sync corpus to the
# box, print coverage. safe to re-run after vm replacement: acquire
# skips present files, ingest skips finished stages, flock stops a
# second copy of this chain.
cd /home/hatch/workspace/audio-ransom-note || exit 1
exec 9>logs/.lexicon-wave.lock
flock -n 9 || { echo "lexicon chain already running"; exit 0; }
echo "lexicon chain start $(date -u +%FT%TZ)"
while pgrep -f 'ransom_note.ingest|acquire_corpus' | grep -v "$$" >/dev/null; do
  # pgrep matches this script's own command line via the pattern in
  # the while test only when invoked through a shell -c wrapper;
  # the flock above is the real guard against duplicates.
  if ! pgrep -af 'ransom_note.ingest|acquire_corpus' | grep -v 'run_lexicon_wave' | grep -v pgrep >/dev/null; then
    break
  fi
  sleep 60
done
echo "queue clear $(date -u +%FT%TZ), acquiring"
python3 -u tools/acquire_corpus_v2.py corpus-v2-lexicon.json
echo "acquire done $(date -u +%FT%TZ), ingesting"
python3 -u -m ransom_note.ingest --manifest corpus-v2-lexicon.json --all
echo "ingest done $(date -u +%FT%TZ), syncing"
bash tools/sync-corpus.sh
python3 -m ransom_note.coverage
echo "lexicon chain done $(date -u +%FT%TZ)"
