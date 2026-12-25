"""renderer: edl + blobs -> wav + render report (spec §8).

usage:
  python3 -m ransom_note.render examples/proof-phrase.yaml
  python3 -m ransom_note.render edl.json --out renders/mine.wav --force

renders land in renders/ (gitignored — corpus v1 is private_only and
rendered audio never enters git, spec §11), named by edl hash unless
--out is given; an existing render for the same hash is reused unless
--force. the report (json, beside the wav) carries per-event applied
shift/stretch/gain, cut points chosen inside handles, warnings, and
the clearance manifest (every source artist/song/rights class, §11).

placement semantics: an event's core start lands at at_s (anchor onset/
free), or quantized to the beat grid (anchor beat); sequential events
(no at_s) follow the previous event's core end + gap_s. handles extend
around the core and are crossfaded, not counted in placement.

boundary_extend (say mode, oz dec 12 2026): word slices decode past
their stored handles (tail cap 180ms, onset cap 40ms) and cut where
the tail energy decays to -40db (or at the trough before the next
source word's attack — whisper boundaries are contiguous, median
neighbor gap 0s, so neighbor cores can't bound extension)
below the core peak window, instead of the first energy minimum in a
~14ms handle — words were audibly cut off early. sequential joins at
gap <= 0 get an equal-power crossfade over the overlap. placement and
core timing are unchanged; only tails/onsets and joins soften.
dec 13 2026 (oz, truncated "bitch"): tail cap 120->180ms (a final
affricate's closure+frication can run past 120ms), dsp.tail_cut_s
gained an affricate guard, and the post edge fade in extend mode is
capped at 5ms — the old 25ms fade was eating the very consonant
the extension had just recovered.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

from . import db as dbmod
from . import dsp
from .edl import Edl, EdlError, load_edl, resolve, rights_check
from .ids import new_ulid

ROOT = Path(__file__).resolve().parent.parent


def _quantize_beat(at_s: float, bpm: float, offset: float) -> float:
    beat = 60.0 / bpm
    return offset + round((at_s - offset) / beat) * beat


def render(edl: Edl, blob_dir: Path) -> tuple[np.ndarray, dict]:
    """render a resolved edl. returns (audio, report dict)."""
    sr = edl.sample_rate
    warnings = rights_check(edl)
    # host bed
    bed = np.zeros((0, 2), dtype=np.float32)
    host_ref_db = None
    if edl.host:
        h = edl.host
        start = float(h.get("start_s", 0))
        dur = h.get("duration_s")
        bed = dsp.decode(blob_dir / f"{h['blob_sha256']}.{h['ext']}", sr,
                         start_s=start, duration_s=dur)
        host_ref_db = dsp.rms_db(bed)
    # per-event extraction + dsp, sequential placement resolved here
    placed = []  # (core_start_sample, audio, core_offset_samples, report)
    cursor_s = 0.0
    for i, e in enumerate(edl.events):
        r = e.row
        core_start, core_end = float(r["start_s"]), float(r["end_s"])
        pre, post = float(r["handle_pre_s"]), float(r["handle_post_s"])
        core_dur = core_end - core_start
        # boundary extension (say mode): word handles average ~14ms,
        # too tight for a sung tail — decode past them (tail cap
        # 180ms, onset cap 40ms), bounded by neighbor cores, and cut
        # where the energy actually decays instead of at the first
        # energy minimum inside the handle.
        extend = edl.boundary_extend and e.source_kind == "word"
        tail_ext_s = onset_ext_s = 0.0
        if extend:
            # neighbor cores do NOT bound the caps: whisper
            # boundaries are contiguous (median gap 0s), so that
            # bound would no-op ~87% of words. dsp.tail_cut_s stops
            # at the trough before the next word's attack instead;
            # onset incursion past prev_end is kept small (25ms)
            # and crossfaded in.
            post_cap = 0.180
            prev_end = r.get("prev_end_s")
            gap_before = 0.040 if prev_end is None else max(
                0.0, core_start - float(prev_end))
            pre_cap = min(0.040, gap_before + 0.025)
            pre_win = min(core_start, max(pre, pre_cap))
            post_win = max(post, post_cap)
        else:
            pre_win, post_win = pre, post
        raw = dsp.decode(blob_dir / f"{r['blob_sha256']}.{r['ext']}", sr,
                         start_s=max(0.0, core_start - pre_win),
                         duration_s=core_dur + pre_win + post_win)
        if extend:
            # offsets inside raw: core is [pre_win, pre_win+core_dur]
            base_pre = min(pre, 0.015)  # always keep a little pre-roll
            onset = dsp.onset_cut_s(raw, sr, pre_win,
                                    pre_win - pre_cap)
            cut_pre = min(pre_win - base_pre, onset)
            onset_ext_s = max(0.0, (pre_win - base_pre) - cut_pre)
            cut_post = dsp.tail_cut_s(raw, sr, pre_win + core_dur,
                                      pre_win + core_dur + post_cap)
            tail_ext_s = max(0.0, cut_post - (pre_win + core_dur))
            pre = pre_win  # core offset math below uses the window
        else:
            # cut points inside handles: pre-handle window is [0, pre],
            # post-handle window is [pre+core, end]
            cut_pre = dsp.choose_cut(raw, sr, 0.0, pre) if pre > 0.005 else 0.0
            cut_post = (dsp.choose_cut(raw, sr, pre + core_dur,
                                       pre + core_dur + post)
                        if post > 0.005 else pre + core_dur)
        seg = raw[int(cut_pre * sr):int(cut_post * sr)]
        core_offset_s = pre - cut_pre  # where the core starts inside seg
        ratio = e.stretch_ratio
        if e.stretch_to_s:
            ratio = e.stretch_to_s / core_dur
        engine = e.engine or edl.engine
        seg = dsp.stretch_and_pitch(engine, seg, sr, ratio, e.pitch_semitones)
        core_offset_s *= ratio
        # loudness: match event rms to host bed rms + intruder offset,
        # then edl gain on top (spec §8.5). no host -> gain only.
        applied_gain = e.gain_db
        if edl.loudness_match and host_ref_db is not None:
            applied_gain += (host_ref_db + edl.intruder_offset_db) - dsp.rms_db(seg)
        seg *= dsp.db_to_lin(applied_gain)  # in-place: no copy per word
        # extend mode: tail already cut at decay (or crossfaded at the
        # join); a long post fade here re-clips final consonants
        # (dec 13 2026). cap it at 5ms, just de-clicking.
        post_fade_ms = (min(e.crossfade_post_ms, 5.0) if extend
                        else e.crossfade_post_ms)
        seg = dsp.apply_edge_fades(seg, sr, e.crossfade_pre_ms, post_fade_ms)
        # placement
        if e.at_s is not None:
            at = e.at_s
            if e.anchor == "beat":
                at = _quantize_beat(at, edl.grid_bpm, edl.grid_offset_s)
        else:
            at = cursor_s + (e.gap_s if i else 0.0)
        core_end_s = at + core_dur * ratio
        cursor_s = max(cursor_s, core_end_s)
        if e.verdict == "rejected":
            warnings.append(f"events[{i}] verdict=rejected — rendered muted "
                            "would lose training context; v0 renders it and flags")
        placed.append({
            "index": i, "kind": e.source_kind, "id": e.source_id,
            "artist": r["artist_name"], "song": r["song_title"],
            "external_id": r["external_id"], "rights_class": r["rights_class"],
            "text": r.get("text"), "engine": engine,
            "at_s": round(at, 4), "core_duration_s": round(core_dur * ratio, 4),
            "pitch_semitones": e.pitch_semitones, "stretch_ratio": round(ratio, 4),
            "gain_db_applied": round(applied_gain, 2),
            "tail_extend_ms": round(tail_ext_s * 1000, 1),
            "onset_extend_ms": round(onset_ext_s * 1000, 1),
            "cut_pre_s": round(core_start - pre + cut_pre, 4),
            "cut_post_s": round(core_start - pre + cut_post, 4),
            "core_range_s": [core_start, core_end],
            "anchor": e.anchor, "duck_db": e.duck_db if e.duck_db is not None else edl.duck_db,
            "_audio": seg, "_core_offset_s": core_offset_s,
            "_sequential": e.at_s is None, "_gap_s": e.gap_s,
        })
    total_s = max([len(bed) / sr] + [p["at_s"] + p["core_duration_s"] + 0.5
                                     for p in placed])
    mix = np.zeros((int(total_s * sr), 2), dtype=np.float32)
    if len(bed):
        spans = [(int(p["at_s"] * sr),
                  int((p["at_s"] + p["core_duration_s"]) * sr), p["duck_db"])
                 for p in placed]
        env = dsp.duck_envelope(len(bed), sr, spans)
        for lo in range(0, len(bed), dsp.BLOCK_FRAMES):
            hi = min(len(bed), lo + dsp.BLOCK_FRAMES)
            mix[lo:hi] += bed[lo:hi] * env[lo:hi, None]
    # boundary-extend joins: consecutive sequential slices with
    # gap <= 0 overlap by (tail extension + pre-roll); equal-power
    # crossfade that overlap instead of butt-joining two edge fades.
    # gap > 0 keeps its semantics — tails decay into the silence.
    if edl.boundary_extend:
        for prev_p, next_p in zip(placed, placed[1:]):
            if not next_p["_sequential"] or next_p["_gap_s"] > 0:
                continue
            prev_start = int((prev_p["at_s"] - prev_p["_core_offset_s"]) * sr)
            next_start = int((next_p["at_s"] - next_p["_core_offset_s"]) * sr)
            overlap = (prev_start + len(prev_p["_audio"])) - next_start
            overlap = min(overlap, int(0.180 * sr))
            if overlap >= 2:
                (prev_p["_audio"], next_p["_audio"]) = \
                    dsp.apply_overlap_crossfade(
                        prev_p["_audio"], next_p["_audio"], overlap)
    for p in placed:
        start = int((p["at_s"] - p["_core_offset_s"]) * sr)
        audio = p.pop("_audio")
        p.pop("_core_offset_s")
        p.pop("_sequential"); p.pop("_gap_s")
        lo, hi = max(0, start), min(len(mix), start + len(audio))
        if hi > lo:
            mix[lo:hi] += audio[lo - start:hi - start]
    # master: loudness normalize to target rms, then true-peak ceiling
    pre_rms = dsp.rms_db(mix)
    mix *= dsp.db_to_lin(edl.master_target_rms_db - pre_rms)
    tp = dsp.true_peak_db(mix)
    ceiling_gain = 0.0
    if tp > edl.true_peak_ceiling_db:
        ceiling_gain = edl.true_peak_ceiling_db - tp
        mix *= dsp.db_to_lin(ceiling_gain)
    report = {
        "title": edl.title, "edl_hash": edl.hash(),
        "distribution_intent": edl.distribution_intent,
        "duration_s": round(len(mix) / sr, 3), "sample_rate": sr,
        "host": ({k: edl.host.get(k) for k in
                  ("artist_name", "title", "external_id", "stem", "start_s",
                   "duration_s", "rights_class")} if edl.host else None),
        "events": placed, "warnings": warnings,
        "master": {"pre_rms_db": round(pre_rms, 2),
                   "target_rms_db": edl.master_target_rms_db,
                   "true_peak_before_ceiling_db": round(tp, 2),
                   "ceiling_db": edl.true_peak_ceiling_db,
                   "ceiling_gain_db": round(ceiling_gain, 2),
                   "final_rms_db": round(dsp.rms_db(mix), 2),
                   "final_true_peak_db": round(dsp.true_peak_db(mix), 2)},
        "clearance_manifest": sorted({
            f"{p['artist']} — {p['song']} ({p['external_id']}, {p['rights_class']})"
            for p in placed} | ({
            f"{edl.host['artist_name']} — {edl.host['title']} "
            f"({edl.host['external_id']}, {edl.host['rights_class']}, host bed)"}
            if edl.host else set())),
    }
    dsp.malloc_trim()
    return mix, report


def store_edl(conn: sqlite3.Connection, edl: Edl) -> str:
    """persist edl + events (spec §4.2). migration: edl.edl_json holds
    the full canonical edl (host window, grid, engine, ducking — fields
    the v0 schema predates); event rows carry the spec'd columns."""
    cols = [r[1] for r in conn.execute("pragma table_info(edl)")]
    if "edl_json" not in cols:
        conn.execute("alter table edl add column edl_json text")
    edl_id = new_ulid()
    conn.execute(
        """insert into edl (id,title,host_song_id,created_by,distribution_intent,
                            render_params_json,edl_json,created_at,source)
           values (?,?,?,?,?,?,?,?,?)""",
        (edl_id, edl.title, edl.host.get("song_id") if edl.host else None,
         "oz", edl.distribution_intent, json.dumps({"hash": edl.hash()}),
         json.dumps(edl.canonical()), dbmod.now_iso(), "render-cli"))
    for e in edl.events:
        conn.execute(
            """insert into edl_event (id,edl_id,free_time_s,source_phrase_id,
                   word_ids_json,gain_db,pitch_shift_semitones,time_stretch_ratio,
                   anchor,crossfade_pre_ms,crossfade_post_ms,verdict,created_at,source)
               values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (new_ulid(), edl_id, e.at_s,
             e.source_id if e.source_kind == "phrase" else None,
             json.dumps([e.source_id]) if e.source_kind == "word" else None,
             e.gain_db, e.pitch_semitones,
             e.stretch_ratio, e.anchor, e.crossfade_pre_ms,
             e.crossfade_post_ms, e.verdict, dbmod.now_iso(), "render-cli"))
    conn.commit()
    return edl_id


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ransom_note.render",
                                 description="render an edl to wav + report")
    ap.add_argument("edl", type=Path)
    ap.add_argument("--db", type=Path, default=ROOT / "ransom.db")
    ap.add_argument("--blobs", type=Path, default=ROOT / "blobs")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--force", action="store_true", help="ignore render cache")
    ap.add_argument("--no-store", action="store_true", help="don't persist edl rows")
    args = ap.parse_args(argv)
    try:
        edl = resolve(dbmod.connect(args.db), load_edl(args.edl))
        warnings = rights_check(edl)  # refuse early, before any dsp
    except EdlError as exc:
        print(f"edl error: {exc}", file=sys.stderr)
        return 2
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    out = args.out or (ROOT / "renders" / f"{edl.hash()}.wav")
    report_path = out.with_suffix(".report.json")
    if out.exists() and report_path.exists() and not args.force:
        print(f"cached render: {out} (edl hash {edl.hash()}; --force to redo)")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    mix, report = render(edl, args.blobs)
    dsp.write_wav(out, mix, edl.sample_rate)
    report_path.write_text(json.dumps(report, indent=2))
    if not args.no_store:
        report["edl_id"] = store_edl(dbmod.connect(args.db), edl)
        report_path.write_text(json.dumps(report, indent=2))
    print(f"rendered {report['duration_s']}s -> {out}")
    print(f"report -> {report_path}")
    for p in report["events"]:
        print(f"  [{p['index']}] {p['at_s']:>6}s {p['artist']} — {p['song']} "
              f"({p['engine']}, pitch {p['pitch_semitones']:+}st, "
              f"stretch x{p['stretch_ratio']}, gain {p['gain_db_applied']:+}db)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
