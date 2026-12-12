#!/bin/bash
# corpus v2 chain: acquire (resumable, skips present) then ingest
# (resumable per stage). safe to re-run after vm replacement; watchdog
# cron re-runs this if no process is alive and tracks remain.
cd /home/hatch/workspace/audio-ransom-note || exit 1
python3 -u tools/acquire_corpus_v2.py
python3 -u -m ransom_note.ingest --manifest corpus-v2.json --all
