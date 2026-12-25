#!/usr/bin/env python3
"""ransom render worker — the K subprocess (one-box wave 3).

the api process (lazy-module tenant, cap 40mb) never imports
numpy/say/render: it auths, then spawns this worker per say.
choose + edl resolve are stdlib+yaml; numpy enters only on a
render cache miss, and process exit returns the whole arena —
footprint stops being "largest render ever" (heap inspection
2026-12-23: api foot 204mb from retained render transients).

protocol: one json request on stdin
  {root, text, gap, engine, pitch, pitch_vary, seed, artist,
   boundary_extend, timing, speechiness}
one json line on stdout: the api payload, or
  {"error": "...", "kind": "value"} for user-facing ValueErrors.
anything else on stderr / nonzero exit = render crash upstream.

concurrency: an flock (RANSOM_RENDER_LOCK, default
/tmp/ransom-render.lock) serializes says box-wide — one heavy
render at a time is the spike-pool gate for this tenant, across
api instances and envs alike. parent sets MALLOC_ARENA_MAX=2.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
from pathlib import Path

CODE_ROOT = Path(os.environ.get(
    "RANSOM_CODE_ROOT", Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(CODE_ROOT))


def say(req: dict) -> dict:
    root = Path(req["root"])
    from ransom_note import db as dbmod
    from ransom_note.edl import ENGINES, resolve
    from ransom_note.flags import flags_path_for, load_flags
    from ransom_note.say import (build_edl, choose,
                                 load_candidates_for, parse_input)

    engine = req.get("engine") or "rubberband"
    if engine not in ENGINES:
        raise ValueError(f"unknown engine: {engine}")
    text = req.get("text") or ""
    parsed = parse_input(text)  # WordParamError -> value error
    tokens = [p.token for p in parsed]
    if not tokens:
        raise ValueError("nothing to say: no words in input")
    if len(tokens) > 60:
        raise ValueError("too long: 60 words max per render")
    seed = int(req.get("seed") or 0)
    if not seed:
        # shuffle within quality shortlist (oz dec 18 2026);
        # seed 0 = "surprise me" — mint one and report it so the
        # render is reproducible after the fact
        import random
        seed = random.randrange(1, 2**31)
    artist = req.get("artist") or None
    conn = dbmod.connect(root / "ransom.db")
    try:
        flags = load_flags(flags_path_for(root / "ransom.db"))
        choices = choose(
            tokens,
            load_candidates_for(
                conn, tokens, params=[p.params for p in parsed],
                artist_bias=artist,
                wrong_ids={wid for wid, f in flags.items() if f.wrong},
                seed=seed, shuffle=True),
            seed=seed, artist_bias=artist,
            puncts=[p.punct for p in parsed],
            params=[p.params for p in parsed], flags=flags)
        words = [{
            "token": ch.token,
            "skipped": ch.candidate is None,
            "word_id": ch.candidate.word_id if ch.candidate else None,
            "artist": ch.candidate.artist if ch.candidate else None,
            "song": ch.candidate.song if ch.candidate else None,
            "confidence": (round(ch.candidate.confidence, 2)
                           if ch.candidate else None),
            "flagged_fallback": ch.flagged_fallback,
        } for ch in choices]
        said = sum(1 for ch in choices if ch.candidate)
        if not said:
            raise ValueError("corpus can't say any of that")
        edl = resolve(conn, build_edl(
            text, choices, gap_s=float(req.get("gap") or 0),
            engine=engine, pitch=float(req.get("pitch") or 0),
            pitch_vary=float(req.get("pitch_vary") or 0), seed=seed,
            boundary_extend=req.get("boundary_extend") is not False,
            timing=req.get("timing") or "model",
            speechiness=float(req.get("speechiness")
                              if req.get("speechiness") is not None
                              else 1.0)))
        out = root / "renders" / f"{edl.hash()}.wav"
        report_path = out.with_suffix(".report.json")
        if not (out.exists() and report_path.exists()):
            # numpy/dsp/render import here and only here: a cache
            # hit never pays the import, a miss pays it in a
            # process that is about to exit.
            from ransom_note import dsp
            from ransom_note.render import render, store_edl
            out.parent.mkdir(parents=True, exist_ok=True)
            mix, report = render(edl, root / "blobs")
            dsp.write_wav(out, mix, edl.sample_rate)
            report["edl_id"] = store_edl(conn, edl)
            report_path.write_text(json.dumps(report, indent=2))
        duration = json.loads(report_path.read_text())["duration_s"]
    finally:
        conn.close()
    return {
        "audio_url": f"/renders/{out.name}",
        "duration_s": duration,
        "coverage_pct": round(100.0 * said / len(choices)),
        "said": said,
        "total": len(choices),
        "skipped": [ch.token for ch in choices if ch.candidate is None],
        "words": words,
        "seed": seed,
    }


def main() -> int:
    req = json.loads(sys.stdin.read() or "{}")
    lock_path = os.environ.get("RANSOM_RENDER_LOCK",
                               "/tmp/ransom-render.lock")
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            payload = say(req)
        except ValueError as exc:
            print(json.dumps({"error": str(exc), "kind": "value"}))
            return 0
    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
