#!/usr/bin/env bash
# sync-corpus.sh — push the growing corpus to the ransom web backend.
#
# oz, dec 12 2026: upload/update data into ransom as ingest goes
# along, not only at the end of a wave. blobs are content-addressed
# so rsync is incremental; the db is snapshotted with sqlite's
# online backup first because ingest may be writing ransom.db
# (wal) while we sync — never rsync the live db file directly.
# order matters: blobs first, then db, so the web service never
# sees rows pointing at blobs that have not arrived yet.
# box edl history is disposable cache; vm db is canonical
# (docs/web.md).
# flags.db is the exception (oz dec 13 2026): word-instance
# feedback is written on the box, so it lives outside ransom.db
# and this script never pushes/overwrites it — instead it pulls
# the box copy back and merges (union by row id) into the vm
# flags.db before pushing the corpus, so cli ranking sees web
# flags and neither side can clobber the other.
set -euo pipefail
cd "$(dirname "$0")/.."

SSH="ssh -i /home/hatch/.ssh/id_ed25519 -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ProxyCommand=none -p 22"
DEST="tacitus@cloud.casuconsulto.click:/srv/projects/ransom"

# temp files under work/tmp, never /tmp: vm /tmp is a 512M tmpfs
# shared with other work, and sqlite merge/snapshot temp files there
# hit "database or disk is full" dec 16 2026 ~22:08 cst while both
# real disks had room. TMPDIR exported so sqlite/python temp files
# (journals, sort spills) land here too.
mkdir -p work/tmp
export TMPDIR="$PWD/work/tmp"
boxflags=""
snap=""
trap 'rm -f "$boxflags" "$snap"' EXIT

# pull box flags first (best effort: absent until first flag)
boxflags="$(mktemp work/tmp/ransom-box-flags.XXXXXX.db)"
if rsync -az -e "$SSH" "$DEST/flags.db" "$boxflags" 2>/dev/null; then
  python3 - "$boxflags" <<'PY'
import sys
from pathlib import Path
from ransom_note.flags import merge_flags
added = merge_flags(Path(sys.argv[1]), Path("flags.db"))
print(f"flags merge: +{added} from box")
PY
fi
rm -f "$boxflags"; boxflags=""

# --delete: vm blob store is canonical; without it migrated-away wav
# stems (dec 14 2026 mp3 storage) would linger on the box forever and
# the 24gb disk fills. order still blobs-then-db, so the service never
# sees a db pointing at a blob that has not arrived; a deleted blob is
# one the incoming db no longer references.
rsync -az --delete -e "$SSH" blobs/ "$DEST/blobs/"

snap="$(mktemp work/tmp/ransom-db-snap.XXXXXX.db)"
python3 - "$snap" <<'PY'
import sqlite3, sys
src = sqlite3.connect("file:ransom.db?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
dst.close(); src.close()
PY
# atomic swap: rsync to a temp name, then mv over ransom.db and
# drop stale -wal/-shm from the previous db copy. replacing the
# db file while its old wal remains = "database disk image is
# malformed" (bit us dec 12 20:24 cst, first incremental sync).
rsync -az -e "$SSH" "$snap" "$DEST/ransom.db.new"
$SSH tacitus@cloud.casuconsulto.click \
  'cd /srv/projects/ransom && mv ransom.db.new ransom.db && rm -f ransom.db-wal ransom.db-shm' 

curl -fsS --max-time 15 https://ransom.casuconsulto.click/health >/dev/null
echo "sync ok $(date -Is)"
