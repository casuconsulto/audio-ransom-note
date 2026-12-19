"""shuffled corpus ingest queue (oz dec 14 2026 ~09:21 cst).

one queue across every corpus-v2*.json manifest instead of sequential
per-wave chains: "pick random ones instead of going in order and make
sure it distributes evenly amongst everything in there as best as
possible so it's not just constantly exurb1a".

order: tracks grouped by artist/channel, shuffled within group
(seeded), then interleaved by sqrt-weighted stride scheduling — a
source with n pending tracks is picked at a rate proportional to
sqrt(n), so exurb1a (87) appears ~4-5x as often as a 4-track source
instead of 22x, small sources stay in the mix for most of the run,
and no two consecutive picks share a source while an alternative
exists.

state persists in work/shuffled-queue.json (seed + order + per-item
status), so restarts resume the same order. each loop rescans
manifests: tracks from newly landed manifests (spoken wave,
youtube-voices, missing-18 if oz picks it) merge into the remaining
pending pool and the remainder is re-interleaved. segment-done
tracks (ransom.db ingest_stage) are never re-ingested.

per item: acquire on demand if audio missing (yt-dlp, 5s pacing,
youtube wall -> defer item 30min and move to next, never hammer),
ingest one track, sync corpus, health check. waits while any foreign
ingest/acquire process is alive so it never parallel-ingests the db.
exits after 3h with an empty queue and no new manifests.
"""
import fcntl
import json
import math
import random
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE_PATH = ROOT / "work" / "shuffled-queue.json"
LOCK_PATH = ROOT / "work" / "shuffled-queue.lock"
OUT = ROOT / "work" / "v2"
YTDLP = "/home/hatch/workspace/venvs/ytdlp/bin/yt-dlp"
WALL_MARKERS = ("403", "sign in to confirm you're not a bot", "not a bot",
                "rate-limit", "429")
# permanent without cookies/intervention — retrying never helps (oz dec 15:
# "evidently they're not transient"; probe found age-gates in the failed set)
PERMANENT_MARKERS = ("sign in to confirm your age", "age-restricted",
                     "private video", "video unavailable", "has been removed",
                     "copyright", "account associated with this video has been terminated")
SEED = 20261214
# transient classes (wall, acquire-fail) get their own counters + exponential
# backoff and never burn the genuine-attempt budget; ingest errors keep 3
TRANSIENT_CAP = 10
BACKOFF_S = (1800, 7200, 21600)  # 30m -> 2h -> 6h, then 6h
ACQUIRE_BACKOFF_S = (600, 1800, 7200, 21600)
IDLE_EXIT_S = 3 * 3600


def classify_acquire_error(err):
    """yt-dlp stderr/stdout (lowercased) -> 'permanent'|'wall'|'fail'."""
    if any(m in err for m in PERMANENT_MARKERS):
        return "permanent"
    if any(m in err for m in WALL_MARKERS):
        return "wall"
    return "fail"


def backoff_s(schedule, n):
    """defer seconds for the n-th (1-based) transient failure."""
    return schedule[min(n - 1, len(schedule) - 1)]


def interleave(items, seed):
    """items: list of dicts with 'artist'. returns reordered list."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for it in items:
        groups[it["artist"]].append(it)
    for g in groups.values():
        rng.shuffle(g)
    total = {a: len(g) for a, g in groups.items()}
    picked = defaultdict(int)
    out, last = [], None
    while len(out) < len(items):
        best, best_key = None, None
        for a, g in groups.items():
            if not g:
                continue
            # stride: next due time under sqrt weighting; lower = sooner
            due = (picked[a] + 0.5) / math.sqrt(total[a])
            key = (due + rng.random() * 0.01, a == last)
            if best_key is None or key < best_key:
                best, best_key = a, key
        # avoid same-source repeat when another source is available
        if best == last:
            alts = [a for a, g in groups.items() if g and a != last]
            if alts:
                best = min(alts, key=lambda a: (picked[a] + 0.5) / math.sqrt(total[a]))
        out.append(groups[best].pop())
        picked[best] += 1
        last = best
    return out


def done_ids():
    db = sqlite3.connect(ROOT / "ransom.db")
    try:
        return {r[0] for r in db.execute(
            "select song_external_id from ingest_stage "
            "where stage='segment' and status='done'")}
    finally:
        db.close()


def scan_manifests():
    """external_id -> queue item, across all corpus manifests."""
    found = {}
    for path in sorted(ROOT.glob("corpus-v*.json")):
        try:
            manifest = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for t in manifest.get("tracks", []):
            eid = t.get("external_id")
            if eid and eid not in found:
                found[eid] = {
                    "external_id": eid, "manifest": path.name,
                    "artist": t.get("artist", "?"), "title": t.get("title", "?"),
                    "status": "pending", "attempts": 0, "defer_until": 0,
                }
    return found


def load_queue():
    if QUEUE_PATH.exists():
        return json.loads(QUEUE_PATH.read_text())
    return {"seed": SEED, "merge_round": 0, "items": []}


def save_queue(q):
    QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = QUEUE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(q, indent=1))
    tmp.rename(QUEUE_PATH)


def refresh(q):
    """merge newly appeared manifest tracks; drop finished; re-interleave
    the pending remainder when anything changed. returns True if changed."""
    done = done_ids()
    found = scan_manifests()
    known = {i["external_id"] for i in q["items"]}
    changed = False
    for i in q["items"]:
        if i["external_id"] in done and i["status"] != "done":
            i["status"] = "done"
            changed = True
    new = [found[e] for e in found if e not in known and e not in done]
    if new:
        q["items"].extend(new)
        changed = True
        print(f"merged {len(new)} new tracks from manifests", flush=True)
    if changed:
        pending = [i for i in q["items"] if i["status"] in ("pending", "deferred")]
        rest = [i for i in q["items"] if i["status"] not in ("pending", "deferred")]
        q["merge_round"] += 1
        q["items"] = rest + interleave(pending, q["seed"] + q["merge_round"])
        save_queue(q)
    return changed


def track_entry(item):
    manifest = json.loads((ROOT / item["manifest"]).read_text())
    for t in manifest["tracks"]:
        if t["external_id"] == item["external_id"]:
            return t
    return None


def audio_dest(t):
    if t.get("audio_url", "").startswith("file://"):
        return OUT / Path(t["audio_url"].removeprefix("file://")).name
    return OUT / f"{t['external_id'].split(':', 1)[1]}.mp3"


def probe_duration_s(path):
    """media duration in seconds via ffprobe, None if unreadable."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def pick_section_raw(candidates, end_s):
    """candidates: [(path, duration_s|None)] -> path long enough to
    contain the section end, preferring .mp3 (stream-copy trim).
    dec 19 2026: watts/biafra full.mp3 conversions were truncated
    (1387s/437s of 3864s/2043s) while full.webm was complete; the
    old code trimmed the mp3 past its end, got a 640-byte stub, and
    reported an empty acquire error 9 times."""
    usable = [(p, d) for p, d in candidates
              if d is not None and d >= end_s - 2]
    if not usable:
        return None
    usable.sort(key=lambda pd: (pd[0].suffix != ".mp3", -pd[1]))
    return usable[0][0]


def acquire(t):
    """download one track if missing.
    returns ('ok'|'wall'|'fail'|'permanent', error_tail)."""
    dest = audio_dest(t)
    if dest.exists() and dest.stat().st_size > 100_000:
        return "ok", ""
    OUT.mkdir(parents=True, exist_ok=True)
    section = t.get("acquire_section")
    cache_id = t["permalink_url"].split("v=")[-1].split("&")[0]
    raw = OUT / f"{cache_id}.full.mp3" if section else dest
    cmd = [YTDLP, "--no-playlist", "--no-warnings", "-x", "--audio-format", "mp3",
           "--audio-quality", "192K", "-o", str(raw.with_suffix(".%(ext)s"))]
    if not section and (t.get("duration_ms") or 0) > 600_000 \
            and not t.get("full_length"):
        cmd += ["--download-sections", "*0-480", "--force-keyframes-at-cuts"]
    cmd.append(t["permalink_url"])
    start_s = end_s = None
    if section:
        start, _, end = section.lstrip("*").partition("-")
        start_s, end_s = float(start), float(end)
        cands = [(p, probe_duration_s(p))
                 for p in sorted(OUT.glob(f"{cache_id}.full.*"))
                 if p.stat().st_size > 100_000]
        chosen = pick_section_raw(cands, end_s)
        if chosen is not None:
            r = subprocess.CompletedProcess(cmd, 0, "", "")
            raw = chosen
        elif cands:
            have = ", ".join(f"{p.name}={d:.0f}s" if d else f"{p.name}=?"
                             for p, d in cands)
            return "fail", (f"section raw too short for end {end_s:.0f}s: "
                            f"{have} (truncated full download?)")
        else:
            r = None
    else:
        r = None
    if r is None:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return "fail", "yt-dlp timeout"
        time.sleep(5)
        if section and r.returncode == 0:
            cands = [(p, probe_duration_s(p))
                     for p in sorted(OUT.glob(f"{cache_id}.full.*"))
                     if p.stat().st_size > 100_000]
            chosen = pick_section_raw(cands, end_s)
            if chosen is None:
                have = ", ".join(f"{p.name}={d:.0f}s" if d else f"{p.name}=?"
                                 for p, d in cands) or "none"
                return "fail", (f"section raw too short for end "
                                f"{end_s:.0f}s after download: {have}")
            raw = chosen
    if r.returncode == 0 and section and raw.exists():
        codec = (["-c", "copy"] if raw.suffix == ".mp3"
                 else ["-c:a", "libmp3lame", "-b:a", "192k"])
        trim = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", str(start_s),
             "-t", str(end_s - start_s), "-i", str(raw), *codec, str(dest)],
            capture_output=True, text=True, timeout=300)
        if trim.returncode != 0:
            return "fail", f"ffmpeg trim: {(trim.stderr or '')[-200:]}"
        got = probe_duration_s(dest) if dest.exists() else None
        if got is None or got < (end_s - start_s) - 5:
            return "fail", (f"ffmpeg trim produced {got}s, "
                            f"expected ~{end_s - start_s:.0f}s from {raw.name}")
    if r.returncode == 0 and dest.exists() and dest.stat().st_size > 100_000:
        return "ok", ""
    err = ((r.stderr or "") + (r.stdout or "")).lower()
    tail = [l for l in err.splitlines() if "error" in l]
    return classify_acquire_error(err), (tail[-1][:300] if tail else err[-300:])


def foreign_ingest_alive():
    r = subprocess.run(["pgrep", "-af", "ransom_note.inges[t]|acquire_corpu[s]"],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


def health():
    try:
        with urllib.request.urlopen(
                "https://api.casuconsulto.click/ransom/health", timeout=15) as resp:
            return resp.status
    except Exception as e:  # noqa: BLE001
        return f"err {e}"


def main():
    dry = "--dry-run" in sys.argv
    q = load_queue()
    refresh(q)
    pending = [i for i in q["items"] if i["status"] in ("pending", "deferred")]
    counts = defaultdict(int)
    for i in pending:
        counts[i["artist"]] += 1
    print(f"queue: {len(pending)} pending, by source: {dict(counts)}", flush=True)
    for n, i in enumerate(pending[:20], 1):
        print(f"  {n}. {i['artist']} - {i['title']}", flush=True)
    if dry:
        return
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another shuffled queue runner holds the lock; exiting", flush=True)
        return
    idle_since = time.time()
    while True:
        refresh(q)
        now = time.time()
        pending = [i for i in q["items"]
                   if i["status"] in ("pending", "deferred")
                   and i.get("defer_until", 0) <= now]
        if not pending:
            waiting = [i for i in q["items"] if i["status"] == "deferred"]
            if waiting:
                time.sleep(120)
                continue
            if time.time() - idle_since > IDLE_EXIT_S:
                print("queue empty 3h, exiting", flush=True)
                return
            time.sleep(120)
            continue
        idle_since = time.time()
        while foreign_ingest_alive():
            print("waiting for foreign ingest to clear", flush=True)
            time.sleep(60)
        item = pending[0]
        print(f"== {item['artist']} - {item['title']} "
              f"({item['external_id']}, attempt {item['attempts'] + 1})", flush=True)
        t = track_entry(item)
        if t is None:
            item["status"] = "failed"
            item["fail_reason"] = "not in manifest"
            save_queue(q)
            continue
        acq, acq_err = acquire(t)
        if acq == "permanent":
            item["status"] = "failed"
            item["fail_reason"] = acq_err
            save_queue(q)
            print(f"acquire permanent — failed, no retry: {acq_err}", flush=True)
            continue
        if acq in ("wall", "fail"):
            # transient: own counter + backoff, genuine attempts untouched
            key = "wall_attempts" if acq == "wall" else "acquire_attempts"
            item[key] = item.get(key, 0) + 1
            if item[key] >= TRANSIENT_CAP:
                item["status"] = "failed"
                item["fail_reason"] = f"{acq} x{item[key]}: {acq_err}"
                print(f"acquire {acq} cap reached — failed: {acq_err}", flush=True)
            else:
                defer = backoff_s(BACKOFF_S if acq == "wall"
                                  else ACQUIRE_BACKOFF_S, item[key])
                item["status"] = "deferred"
                item["defer_until"] = time.time() + defer
                item["last_error"] = acq_err
                print(f"acquire {acq} #{item[key]} — deferred {defer // 60}min: "
                      f"{acq_err}", flush=True)
            # move to back of pending so others proceed
            q["items"].remove(item)
            q["items"].append(item)
            save_queue(q)
            continue
        item["attempts"] += 1
        r = subprocess.run(
            [sys.executable, "-u", "-m", "ransom_note.ingest",
             "--manifest", item["manifest"], "--track", item["external_id"]],
            cwd=ROOT)
        if r.returncode == 0:
            item["status"] = "done"
        elif item["attempts"] < 3:
            item["status"] = "deferred"
            item["defer_until"] = time.time() + 600
            q["items"].remove(item)
            q["items"].append(item)
        else:
            item["status"] = "failed"
            item["fail_reason"] = f"ingest rc={r.returncode} x{item['attempts']}"
        save_queue(q)
        subprocess.run(["bash", "tools/sync-corpus.sh"], cwd=ROOT)
        print(f"health {health()}", flush=True)


if __name__ == "__main__":
    main()
