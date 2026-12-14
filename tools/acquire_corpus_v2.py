"""acquire corpus v2 audio via yt-dlp (retention-pond mechanism, vm egress).

reads corpus-v2.json (or a manifest path given as argv[1], e.g. the
tom waits addendum corpus-v2-waits.json), downloads bestaudio->mp3
to work/v2/<id>.mp3
(outside git), skips files already present, sleeps between downloads,
stops the whole run on a youtube wall (403/sign-in/bot) instead of
hammering. per-track failures are logged and listed, never substituted.
"""
import json, subprocess, sys, time
from pathlib import Path

YTDLP = "/home/hatch/workspace/venvs/ytdlp/bin/yt-dlp"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "work" / "v2"
WALL_MARKERS = ("403", "sign in to confirm", "not a bot", "rate-limit", "429")

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "corpus-v2.json"
    if not manifest_path.is_absolute():
        manifest_path = ROOT / manifest_path
    manifest = json.loads(manifest_path.read_text())
    done = skipped = 0
    failed = []
    for t in manifest["tracks"]:
        vid = t["external_id"].split(":", 1)[1]
        # dest follows the manifest audio_url filename when it is a
        # local path (continuation parts share a video id)
        dest = OUT / f"{vid}.mp3"
        if t.get("audio_url", "").startswith("file://"):
            dest = OUT / Path(t["audio_url"].removeprefix("file://")).name
        if dest.exists() and dest.stat().st_size > 100_000:
            skipped += 1
            print(f"skip present {t['artist']} - {t['title']}", flush=True)
            continue
        # explicit section (watts full-lecture continuation, dec 13
        # 2026): --download-sections streams through ffmpeg at
        # throttled speed and timed out at 900s on a 44min remainder,
        # so download full audio fast and trim locally instead
        section = t.get("acquire_section")
        # full-download cache keyed by video id (dec 14 2026 spoken
        # wave): album parts share one download instead of fetching
        # a multi-hour album once per 30-minute part. cache lives in
        # work/v2 outside git and is kept for resumability.
        cache_id = t["permalink_url"].split("v=")[-1].split("&")[0]
        raw = OUT / f"{cache_id}.full.mp3" if section else dest
        cmd = [YTDLP, "--no-playlist", "--no-warnings", "-x", "--audio-format", "mp3",
               "--audio-quality", "192K", "-o", str(raw.with_suffix(".%(ext)s"))]
        if not section and (t.get("duration_ms") or 0) > 600_000:
            # long spoken-word sources: first 8 minutes is plenty of
            # vocabulary and keeps ingest tractable (manifest docs)
            cmd += ["--download-sections", "*0-480", "--force-keyframes-at-cuts"]
        cmd.append(t["permalink_url"])
        if section and raw.exists() and raw.stat().st_size > 100_000:
            print(f"reuse cached full {cache_id} for {t['title']}", flush=True)
            r = subprocess.CompletedProcess(cmd, 0, "", "")
        else:
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
            except subprocess.TimeoutExpired:
                r = subprocess.CompletedProcess(cmd, 1, "", "acquire timeout 1800s")
        if r.returncode == 0 and section and raw.exists():
            start, _, end = section.lstrip("*").partition("-")
            trim = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", start, "-to", end,
                 "-i", str(raw), "-c", "copy", str(dest)],
                capture_output=True, text=True, timeout=300)
            if trim.returncode != 0:
                r = subprocess.CompletedProcess(cmd, 1, "", trim.stderr[-400:])
        if r.returncode == 0 and dest.exists():
            done += 1
            print(f"ok {t['artist']} - {t['title']} ({dest.stat().st_size} bytes)", flush=True)
        else:
            err = (r.stderr or r.stdout).strip()[-400:]
            failed.append({"external_id": t["external_id"], "artist": t["artist"],
                           "title": t["title"], "error": err})
            print(f"FAIL {t['artist']} - {t['title']}: {err}", flush=True)
            if any(m in err.lower() for m in WALL_MARKERS):
                print("youtube wall detected — stopping acquisition, not hammering", flush=True)
                break
        time.sleep(5)
    print(f"acquired {done}, already present {skipped}, failed {len(failed)}")
    for f in failed:
        print("failed:", f["artist"], "-", f["title"], f["external_id"])

if __name__ == "__main__":
    main()
