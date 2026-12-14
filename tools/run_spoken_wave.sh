#!/bin/bash
# spoken wave chain (oz dec 14 2026): biafra complete spoken catalogue
# + watts/hall long-form + exurb1a. waits for ingest queue ahead
# (darkie) to clear, acquire (resumable, stops on youtube wall),
# ingest per track with sync after each. safe to re-run: flock,
# acquire skips present, ingest skips finished stages.
cd /home/hatch/workspace/audio-ransom-note || exit 1
mkdir -p logs
exec 9>logs/.spoken-wave.lock
flock -n 9 || { echo "spoken chain already running"; exit 0; }
echo "spoken chain start $(date -u +%FT%TZ)"
while pgrep -af 'ransom_note.ingest|acquire_corpus' | grep -v run_spoken_wave | grep -v pgrep >/dev/null; do sleep 60; done
echo "queue clear $(date -u +%FT%TZ), acquiring"
python3 -u tools/acquire_corpus_v2.py corpus-v2-spoken.json
echo "acquire done $(date -u +%FT%TZ), ingesting per track"
for id in $(python3 -c "import json;print(' '.join(t['external_id'] for t in json.load(open('corpus-v2-spoken.json'))['tracks']))"); do
  # another chain may have started while we waited between tracks;
  # ingest itself is stage-resumable, but don't parallel the same db
  while pgrep -af 'ransom_note.ingest' | grep -v pgrep >/dev/null; do sleep 60; done
  echo "== $id $(date -u +%FT%TZ)"
  python3 -u -m ransom_note.ingest --manifest corpus-v2-spoken.json --track "$id" || echo "INGEST FAIL $id"
  bash tools/sync-corpus.sh || echo "SYNC FAIL after $id"
done
python3 -m ransom_note.coverage
curl -s -o /dev/null -w 'health %{http_code}\n' https://api.casuconsulto.click/ransom/health
echo "spoken chain done $(date -u +%FT%TZ)"
