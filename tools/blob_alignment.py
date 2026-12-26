#!/usr/bin/env python3
"""align ransom blobs to la.playa media where they are byte-identical.

wave4 add-on (2026-12-25): once ransom and la.playa both live on ec2,
a ransom blob that already exists byte-for-byte in the la.playa media
tree (~/music-audio, served as audio.casuconsulto.click) does not need
a second copy in blobs/. alignment replaces blobs/<sha256>.<ext> with
a symlink to the la.playa file. every reader (render, say, verify,
ingest) opens blobs/<sha256>.<ext> by path, so a symlink is
transparent and renders stay byte-identical by construction — the
bytes do not change, only which directory entry names them.

only exact sha256 matches align. a song that exists in la.playa with
different bytes (re-encode, truncated ingest download, different
bitrate) does NOT align: word/phrase offsets and render output are
defined against the ransom copy, and swapping bytes would change
renders. demucs vocal/instrumental stems and spoken-word mixes that
la.playa does not carry stay in blobs/ — they are the corpus, not a
duplicate of the player library.

usage:
  # audit: classify every blob/song against the media tree, write manifest
  python3 tools/blob_alignment.py audit \
      --db data/ransom.db --blobs data/blobs \
      --media-root ~/music-audio --manifest alignment.json

  # apply: verify hashes, snapshot originals to the rollback dir,
  # replace each aligned blob with a symlink to the media file
  python3 tools/blob_alignment.py apply \
      --blobs data/blobs --media-root ~/music-audio \
      --manifest alignment.json --rollback-dir ~/backups/ransom-align

  # check: every manifest link resolves and hashes to its name;
  # with --db, every blob row resolves to an existing file
  python3 tools/blob_alignment.py check \
      --db data/ransom.db --blobs data/blobs \
      --media-root ~/music-audio --manifest alignment.json

  # rollback: restore the snapshotted originals over the symlinks
  python3 tools/blob_alignment.py rollback \
      --blobs data/blobs --manifest alignment.json \
      --rollback-dir ~/backups/ransom-align

the manifest is the durable record: sha256, bytes, media-relative
path, and the song it belongs to. the rollback snapshot is kept only
until render/coverage proof passes; after that the manifest plus any
other corpus copy (vm/cloudzy) is the way back.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path

YT_ID_RE = re.compile(r"\[([A-Za-z0-9_-]{11})\]\.mp3$", re.IGNORECASE)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def media_index(media_root: Path) -> tuple[dict[int, list[Path]], dict[str, Path]]:
    """(size -> paths, youtube id -> path) for mp3s under media_root.

    size is the cheap filter: byte-identical files have equal size, so
    only size-matching media files ever get hashed.
    """
    by_size: dict[int, list[Path]] = collections.defaultdict(list)
    by_yt: dict[str, Path] = {}
    for path in sorted(media_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() != ".mp3":
            continue
        by_size[path.stat().st_size].append(path)
        m = YT_ID_RE.search(path.name)
        if m:
            by_yt.setdefault(m.group(1), path)
    return by_size, by_yt


def audit(db_path: Path, media_root: Path) -> dict:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    blobs = {r["sha256"]: dict(r) for r in conn.execute(
        "select sha256, ext, bytes from blob")}
    kinds: dict[str, set[str]] = collections.defaultdict(set)
    songs: dict[str, dict] = {}
    for r in conn.execute(
            """select s.external_id, s.title, a.name as artist,
                      st.kind, st.blob_sha256 as sha, b.bytes
               from song s join artist a on a.id = s.artist_id
               join stem st on st.song_id = s.id
               join blob b on b.sha256 = st.blob_sha256"""):
        kinds[r["sha"]].add(r["kind"])
        song = songs.setdefault(r["external_id"], {
            "external_id": r["external_id"], "title": r["title"],
            "artist": r["artist"], "stems": {}})
        song["stems"][r["kind"]] = (r["sha"], r["bytes"])
    conn.close()

    by_size, by_yt = media_index(media_root)
    media_files = sum(len(v) for v in by_size.values())

    matches = []
    matched_sha = set()
    for sha, blob in sorted(blobs.items()):
        for candidate in by_size.get(blob["bytes"], []):
            if sha256_file(candidate) == sha:
                matched_sha.add(sha)
                owners = [s for s in songs.values()
                          if any(v[0] == sha for v in s["stems"].values())]
                matches.append({
                    "sha256": sha,
                    "ext": blob["ext"],
                    "bytes": blob["bytes"],
                    "stem_kinds": sorted(kinds[sha]),
                    "media_path": str(candidate.relative_to(media_root)),
                    "songs": [{"external_id": s["external_id"],
                               "artist": s["artist"],
                               "title": s["title"]} for s in owners],
                })
                break

    # song-level classification by mix stem: the only stem la.playa
    # could plausibly duplicate (it carries mixes, not demucs stems).
    song_cats: collections.Counter = collections.Counter()
    song_cat_bytes: collections.Counter = collections.Counter()
    for ext_id, song in songs.items():
        sha, nbytes = song["stems"]["mix"]
        if sha in matched_sha:
            cat = "mix_byte_identical_in_media"
        elif ext_id.removeprefix("yt:") in by_yt:
            cat = "song_in_media_mix_bytes_differ"
        else:
            cat = "song_absent_from_media"
        song_cats[cat] += 1
        song_cat_bytes[cat] += nbytes

    blob_cats: collections.Counter = collections.Counter()
    blob_cat_bytes: collections.Counter = collections.Counter()
    for sha, blob in blobs.items():
        cat = "+".join(sorted(kinds[sha]))
        if sha in matched_sha:
            cat += " (media identical)"
        blob_cats[cat] += 1
        blob_cat_bytes[cat] += blob["bytes"]

    return {
        "schema": 1,
        "media_root_name": media_root.name,
        "totals": {
            "songs": len(songs),
            "blobs": len(blobs),
            "blob_bytes": sum(b["bytes"] for b in blobs.values()),
            "media_mp3_files": media_files,
            "aligned_blobs": len(matches),
            "aligned_bytes": sum(m["bytes"] for m in matches),
        },
        "songs_by_mix_alignment": dict(song_cats),
        "song_mix_bytes_by_alignment": dict(song_cat_bytes),
        "blobs_by_stem_kind": dict(blob_cats),
        "blob_bytes_by_stem_kind": dict(blob_cat_bytes),
        "matches": matches,
    }


def _blob_path(blobs_dir: Path, match: dict) -> Path:
    return blobs_dir / f"{match['sha256']}.{match['ext']}"


def apply_alignment(blobs_dir: Path, media_root: Path, manifest: dict,
                    rollback_dir: Path) -> list[str]:
    """snapshot originals, then symlink each aligned blob to media.

    idempotent: a blob already symlinked to the right media file is
    left alone (and its snapshot, if present, is kept). refuses to
    touch anything whose bytes do not hash to the manifest sha256.
    """
    rollback_dir.mkdir(parents=True, exist_ok=True)
    done = []
    for match in manifest["matches"]:
        blob = _blob_path(blobs_dir, match)
        media = media_root / match["media_path"]
        if not media.is_file():
            raise SystemExit(f"media file missing: {media}")
        if sha256_file(media) != match["sha256"]:
            raise SystemExit(f"media hash mismatch, refusing: {media}")
        if blob.is_symlink():
            if os.path.realpath(blob) == os.path.realpath(media):
                done.append(f"already aligned {match['sha256']}")
                continue
            raise SystemExit(f"blob is a symlink elsewhere, refusing: {blob}")
        if not blob.is_file():
            raise SystemExit(f"blob missing, refusing: {blob}")
        if sha256_file(blob) != match["sha256"]:
            raise SystemExit(f"blob hash mismatch, refusing: {blob}")
        snapshot = rollback_dir / blob.name
        if not snapshot.exists():
            shutil.copyfile(blob, snapshot)
        if sha256_file(snapshot) != match["sha256"]:
            raise SystemExit(f"snapshot hash mismatch, refusing: {snapshot}")
        blob.unlink()
        blob.symlink_to(media)
        if sha256_file(blob) != match["sha256"]:
            raise SystemExit(f"post-link hash mismatch: {blob}")
        done.append(f"aligned {match['sha256']} -> {match['media_path']}")
    return done


def rollback_alignment(blobs_dir: Path, manifest: dict,
                       rollback_dir: Path) -> list[str]:
    done = []
    for match in manifest["matches"]:
        blob = _blob_path(blobs_dir, match)
        snapshot = rollback_dir / blob.name
        if not snapshot.is_file():
            raise SystemExit(f"snapshot missing, refusing: {snapshot}")
        if sha256_file(snapshot) != match["sha256"]:
            raise SystemExit(f"snapshot hash mismatch, refusing: {snapshot}")
        if blob.is_symlink() or blob.exists():
            blob.unlink()
        shutil.copyfile(snapshot, blob)
        if sha256_file(blob) != match["sha256"]:
            raise SystemExit(f"restored hash mismatch: {blob}")
        done.append(f"restored {match['sha256']}")
    return done


def check_alignment(blobs_dir: Path, media_root: Path, manifest: dict,
                    db_path: Path | None = None) -> list[str]:
    problems = []
    for match in manifest["matches"]:
        blob = _blob_path(blobs_dir, match)
        media = media_root / match["media_path"]
        if not blob.is_symlink():
            problems.append(f"not a symlink: {blob}")
        elif os.path.realpath(blob) != os.path.realpath(media):
            problems.append(f"link target drifted: {blob} -> {os.readlink(blob)}")
        if not blob.exists():
            problems.append(f"dangling link: {blob}")
        elif sha256_file(blob) != match["sha256"]:
            problems.append(f"hash mismatch through link: {blob}")
    if db_path is not None:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        for sha, ext in conn.execute("select sha256, ext from blob"):
            if not (blobs_dir / f"{sha}.{ext}").exists():
                problems.append(f"blob row without file: {sha}.{ext}")
        conn.close()
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("audit", "apply", "check", "rollback"):
        p = sub.add_parser(name)
        p.add_argument("--blobs", type=Path)
        p.add_argument("--db", type=Path)
        p.add_argument("--media-root", type=Path)
        p.add_argument("--manifest", type=Path, required=True)
        p.add_argument("--rollback-dir", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "audit":
        manifest = audit(args.db, args.media_root)
        args.manifest.write_text(json.dumps(manifest, indent=2) + "\n")
        print(json.dumps(manifest["totals"], indent=2))
        print(json.dumps(manifest["songs_by_mix_alignment"], indent=2))
        return 0

    manifest = json.loads(args.manifest.read_text())
    if args.cmd == "apply":
        for line in apply_alignment(args.blobs, args.media_root,
                                    manifest, args.rollback_dir):
            print(line)
        return 0
    if args.cmd == "rollback":
        for line in rollback_alignment(args.blobs, manifest,
                                       args.rollback_dir):
            print(line)
        return 0
    problems = check_alignment(args.blobs, args.media_root, manifest,
                               db_path=args.db)
    for problem in problems:
        print(f"PROBLEM {problem}")
    print(f"check: {len(manifest['matches'])} aligned, "
          f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
