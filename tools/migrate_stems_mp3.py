#!/usr/bin/env python3
"""migrate wav stems to mp3 storage (oz dec 14 2026).

stems were stored as wav: ~1411kbps copies of audio that arrived as
~163kbps mp3. oz: "you're already downloading highly compressed audio
streams anyway, why convert a compressed audio stream to a fatter
version of itself?" 128kbps mp3 is fine for stems.

per wav vocal/instrumental stem:
  separation:none  -> vocal stem repoints at the mix blob (same audio,
                      stored once; the decoded wav copy is deleted)
  demucs           -> wav encoded to 128k mp3 (libmp3lame, gapless),
                      duration verified against the wav, stem repoints
then unreferenced blobs (rows + files) are deleted, and stale
work/demucs + work/noseparation copies are removed.

stem ids never change, so phrase/word rows are untouched. idempotent:
a second run finds no wav stems and does nothing. --exclude-external-id
skips a track whose ingest is in flight under old code (its segment
stage still expects the wav path); rerun after it finishes.

usage: python3 tools/migrate_stems_mp3.py [--dry-run]
           [--exclude-external-id yt:...] [--workers 3]
"""
import argparse
import json
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ransom_note.blobs import BlobStore
from ransom_note.db import now_iso
from ransom_note.dsp import STEM_MP3_BITRATE, encode_mp3
from ransom_note.ingest import probe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "ransom.db"))
    ap.add_argument("--blobs", default=str(ROOT / "blobs"))
    ap.add_argument("--work", default=str(ROOT / "work"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--exclude-external-id", action="append", default=[])
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    conn = sqlite3.connect(args.db, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=wal")
    store = BlobStore(Path(args.blobs))
    excluded = set(args.exclude_external_id)

    rows = conn.execute(
        """select st.id, st.song_id, st.kind, st.blob_sha256,
                  st.separation_json, st.duration_s, b.bytes,
                  s.external_id
           from stem st join blob b on b.sha256 = st.blob_sha256
           join song s on s.id = st.song_id
           where b.ext = 'wav' and st.kind in ('vocal', 'instrumental')
           order by s.external_id, st.kind""").fetchall()
    rows = [r for r in rows if r["external_id"] not in excluded]
    print(f"{len(rows)} wav stems to migrate "
          f"({sum(r['bytes'] for r in rows) / 1e9:.2f} gb), "
          f"excluded: {sorted(excluded) or 'none'}")
    if args.dry_run:
        for r in rows:
            print(f"  {r['external_id']} {r['kind']} "
                  f"{r['bytes'] / 1e6:.0f}mb {r['separation_json']}")
        return 0

    mixes = {r["song_id"]: r for r in conn.execute(
        "select song_id, blob_sha256, duration_s from stem where kind='mix'")}
    tmp_dir = Path(args.blobs) / ".migrate-tmp"
    tmp_dir.mkdir(exist_ok=True)

    def convert(row):
        """-> (row, target_sha, target_ext, target_bytes) or raises."""
        sep = json.loads(row["separation_json"] or "{}")
        if sep.get("method") == "none":
            mix = mixes.get(row["song_id"])
            if mix is None:
                raise RuntimeError(f"{row['external_id']}: no mix stem")
            if (row["duration_s"] and mix["duration_s"]
                    and abs(row["duration_s"] - mix["duration_s"]) > 1.0):
                raise RuntimeError(
                    f"{row['external_id']}: vocal {row['duration_s']}s vs "
                    f"mix {mix['duration_s']}s — refusing dedupe")
            return row, mix["blob_sha256"], None, 0
        src = store.path_for(row["blob_sha256"], "wav")
        dst = tmp_dir / f"{row['blob_sha256']}.mp3"
        encode_mp3(src, dst)
        info = probe(dst)
        if not info.get("duration_s"):
            raise RuntimeError(f"{row['external_id']}: mp3 probe failed")
        if row["duration_s"] and abs(info["duration_s"] - row["duration_s"]) > 0.1:
            raise RuntimeError(
                f"{row['external_id']} {row['kind']}: duration "
                f"{row['duration_s']}s wav vs {info['duration_s']}s mp3")
        return row, dst, info, dst.stat().st_size

    done = failed = 0
    reclaimed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for fut in [pool.submit(convert, r) for r in rows]:
            try:
                row, target, info, nbytes = fut.result()
            except Exception as e:
                failed += 1
                print(f"  FAILED {e}", file=sys.stderr)
                continue
            sep = json.loads(row["separation_json"] or "{}")
            if info is None:  # dedupe to mix blob
                sha = target
                sep["storage"] = "mix-blob"
            else:
                sha, dest, _ = store.put_file(target, "mp3")
                conn.execute("insert or ignore into blob values (?,?,?,?)",
                             (sha, "mp3", dest.stat().st_size, now_iso()))
                sep["storage"] = f"mp3-{STEM_MP3_BITRATE}"
                target.unlink(missing_ok=True)
            clash = conn.execute(
                "select id from stem where song_id=? and kind=? "
                "and blob_sha256=? and id<>?",
                (row["song_id"], row["kind"], sha, row["id"])).fetchone()
            if clash:  # an mp3 twin already exists; drop the wav stem row
                conn.execute("update phrase set stem_id=? where stem_id=?",
                             (clash["id"], row["id"]))
                conn.execute("update word set stem_id=? where stem_id=?",
                             (clash["id"], row["id"]))
                conn.execute("delete from stem where id=?", (row["id"],))
            else:
                conn.execute(
                    "update stem set blob_sha256=?, separation_json=?, "
                    "sample_rate=coalesce(?, sample_rate), "
                    "channels=coalesce(?, channels), "
                    "duration_s=coalesce(?, duration_s) where id=?",
                    (sha, json.dumps(sep),
                     info.get("sample_rate") if info else None,
                     info.get("channels") if info else None,
                     info.get("duration_s") if info else None,
                     row["id"]))
            conn.commit()
            done += 1
            reclaimed += row["bytes"] - nbytes
            if done % 25 == 0:
                print(f"  {done}/{len(rows)} migrated")
    print(f"migrated {done}, failed {failed}, "
          f"stem bytes reclaimed {reclaimed / 1e9:.2f} gb")

    # delete unreferenced blobs (rows + files)
    orphans = conn.execute(
        """select sha256, ext, bytes from blob
           where sha256 not in (select blob_sha256 from stem)""").fetchall()
    freed = 0
    for o in orphans:
        store.path_for(o["sha256"], o["ext"]).unlink(missing_ok=True)
        conn.execute("delete from blob where sha256=?", (o["sha256"],))
        freed += o["bytes"]
    conn.commit()
    print(f"deleted {len(orphans)} unreferenced blobs, {freed / 1e9:.2f} gb")
    shutil.rmtree(tmp_dir, ignore_errors=True)

    # stale work copies of stems (demucs/noseparation wav dirs)
    keep = {e.replace(":", "_") for e in excluded}
    for sub in ("demucs", "noseparation"):
        base = Path(args.work) / sub
        if not base.exists():
            continue
        for child in base.iterdir():
            if child.name in keep:
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
