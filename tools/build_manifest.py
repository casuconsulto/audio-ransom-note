#!/usr/bin/env python3
"""generate corpus-v1.json from la.playa data.json (spec §5, corpus v1).

36 tracks: all Glorb (20) + Blorg (9) as filed, 6 Glorb-channel tracks filed
under other artist names (canonical attribution corrected here — artist field
in the pond is a suggestion, not a key), plus Kevin Gates "Fuk Em".
metadata only, no audio. all rights_class private_only (spec §11).
"""
import json
import sys
from pathlib import Path

# external_id -> canonical artist, for tracks filed under other names
MISFILED = {
    "yt:2N8tK4By-n4": "Glorb",  # THE FORMULA, filed as Mr Swags
    "yt:1nrqvlJGm5o": "Glorb",  # KRAB WALK, filed as Mr Swags
    "yt:b0iu0z2EM4g": "Glorb",  # STD, filed as Dankton
    "yt:isH26Dyec6w": "Glorb",  # KYS, filed as Dankton
    "yt:O96K_E7uhJ4": "Glorb",  # FUN, filed as SpongeOpp
    "yt:YlwBeTDFnFo": "Glorb",  # Gary Hit'Em, filed as NawnSense! - Topic
}
FIRST_INGEST = "yt:YlwBeTDFnFo"  # Gary Hit'Em — singing test case


def build(data_path: Path) -> dict:
    tracks = json.loads(data_path.read_text())
    by_id = {t["id"]: t for t in tracks}
    selected = []
    for t in tracks:
        if t["artist"] in ("Glorb", "Blorg", "Kevin Gates") or t["id"] in MISFILED:
            selected.append(t)
    missing = [i for i in MISFILED if i not in by_id]
    if missing:
        raise SystemExit(f"mis-filed ids not in data.json: {missing}")
    if len(selected) != 36:
        raise SystemExit(f"expected 36 corpus tracks, got {len(selected)}")
    entries = []
    for t in selected:
        entries.append({
            "external_id": t["id"],
            "title": t["title"],
            "artist": MISFILED.get(t["id"], t["artist"]),
            "filed_artist": t["artist"],
            "album": t.get("album"),
            "duration_ms": t.get("duration_ms"),
            "audio_url": t["audio_url"],
            "permalink_url": t.get("permalink_url"),
            "rights_class": "private_only",
            "first_ingest": t["id"] == FIRST_INGEST,
        })
    # Gary first, then artist/title — ingest order is manifest order
    entries.sort(key=lambda e: (not e["first_ingest"], e["artist"], e["title"].lower()))
    return {
        "corpus": "v1",
        "generated_from": str(data_path),
        "note": "36 retention-pond tracks: all Glorb + Blorg + Kevin Gates Fuk Em; "
                "6 Glorb tracks corrected from mis-filed artist names. "
                "metadata only, no audio; all private_only (spec §11).",
        "track_count": len(entries),
        "tracks": entries,
    }


if __name__ == "__main__":
    data = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        Path.home() / "workspace/vercel-apps/player/data.json"
    out = Path(__file__).resolve().parent.parent / "corpus-v1.json"
    manifest = build(data)
    out.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {out} ({manifest['track_count']} tracks)")
