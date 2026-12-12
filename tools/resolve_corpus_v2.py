"""resolve corpus v2 picks to youtube ids (search only, no download).

writes corpus-v2.json manifest: metadata only, explicit ids, private_only,
audio_url points at the local acquisition path (work/v2/<id>.mp3, outside
git) so ingest register reads the acquired file. acquisition is a separate
step (tools/acquire_corpus_v2.py) run after the manifest is committed.
"""
import json, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from corpus_v2_picks import PICKS

YTDLP = "/home/hatch/workspace/venvs/ytdlp/bin/yt-dlp"
ROOT = Path(__file__).resolve().parent.parent

def resolve(query):
    out = subprocess.run(
        [YTDLP, "--no-playlist", "--no-warnings", "--print",
         "%(id)s\t%(duration)s\t%(title)s", f"ytsearch1:{query}"],
        capture_output=True, text=True, timeout=120)
    line = out.stdout.strip().splitlines()
    if not line:
        return None, out.stderr.strip()[-300:]
    vid, dur, title = line[0].split("\t", 2)
    return (vid, int(float(dur)) if dur not in ("NA", "") else None, title), None

def main():
    cache_path = ROOT / "work" / "v2-resolved-cache.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    tracks, failed = [], []
    for i, (cell, artist, title, query) in enumerate(PICKS):
        key = f"{artist}|{title}"
        if key in cache:
            got, err = tuple(cache[key]), None
        else:
            got, err = resolve(query)
            if got:
                cache[key] = list(got)
                cache_path.parent.mkdir(exist_ok=True)
                cache_path.write_text(json.dumps(cache, indent=1))
        if got is None:
            failed.append({"cell": cell, "artist": artist, "title": title, "error": err})
            print(f"FAIL {artist} - {title}: {err}", flush=True)
        else:
            vid, dur, found = got
            tracks.append({
                "external_id": f"yt:{vid}", "cell": cell, "title": title,
                "artist": artist, "found_title": found, "album": None,
                "duration_ms": dur * 1000 if dur else None,
                "audio_url": f"file://{ROOT}/work/v2/{vid}.mp3",
                "permalink_url": f"https://www.youtube.com/watch?v={vid}",
                "rights_class": "private_only",
                "first_ingest": i < 2,
            })
            print(f"ok {cell} {artist} - {title} -> {vid} {dur}s [{found}]", flush=True)
        time.sleep(2)
    manifest = {
        "corpus": "v2-first-wave",
        "note": "genre grid x coverage first wave (oz approved dec 12 2026): "
                "acceptance pair first, ~1 voice/cell, must-haves Toots & the "
                "Maytals / Alan Watts / Jello Biafra / Tommy Wright III / "
                "Diggy Graves included. metadata only, no audio; all "
                "private_only (spec section 11). audio_url = local "
                "acquisition path outside git.",
        "track_count": len(tracks), "tracks": tracks, "resolve_failed": failed,
    }
    (ROOT / "corpus-v2.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f"wrote corpus-v2.json: {len(tracks)} resolved, {len(failed)} failed")

if __name__ == "__main__":
    main()
