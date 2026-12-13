"""gap/timing model v0 for say mode (oz dec 12, 2026).

oz's framing: "anticipate the proper timings for each audio slice
and adjust the gap or timing between slices so it sounds more like
spoken speech changing voices rapidly than just a bunch of discrete
chopped up vocal samples." keep the voice/pitch mismatch — plausible
timing, not seamlessness.

the honest problem: the corpus is mostly sung, and whisper word
boundaries are contiguous — 88% of consecutive in-phrase word pairs
have a natural gap of exactly 0s (measured dec 12, 2026, 8,852
pairs). sung gaps are not speech gaps, and a model that parrots
them just re-learns "gap = 0", which is where we started.

so v0 splits the job:
  1. a ridge regression (numpy; sklearn is not installed and
     downloads are out of bounds) learns gap *propensity* from the
     corpus's own consecutive word pairs — in-phrase pairs plus
     phrase-boundary pairs (last word of a phrase -> first of the
     next, same song), which is where real pauses live. label =
     next.start - prev.end clamped to [0, 0.8]s, target log1p(ms).
  2. a speechiness transform maps predicted sung propensity to
     speech-like timing at inference: a small positive floor,
     scaled prediction, punctuation pauses (comma/period from the
     typed sentence — training phrases carry no punctuation, so
     phrase-final is the training-side proxy), and seeded jitter
     so repeated tokens ("d d d d...", oz's favorite) don't
     machine-gun at one interval.

weights are derived from the private_only corpus, so they are data:
ransom_note/timing_weights.json is gitignored like the db, retrained
with `python3 -m ransom_note.timing train` (read-only db). it rides
the deploy sync set because it lives inside ransom_note/. with no
weights file present, predict_gap falls back to a hand-set heuristic
with the same shape — a fresh clone still talks, just dumber.

spoken-word calibration check (dec 13, 2026, Alan Watts / Jello
Biafra ingested): whisper boundaries are contiguous for real speech
too — 95% of spoken in-phrase gaps are exactly 0 — so fitting the
speechiness transform to them would just re-learn "gap = 0", the
trap v0 exists to avoid. phrase-final spoken gaps (median ~0.54s)
are biased upward by the segmenter, which splits phrases on long
pauses. so speechiness stays asserted, now with evidence; train()
reports the spoken stats so the check re-runs every retrain. docs:
docs/timing-model.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
WEIGHTS_PATH = Path(__file__).resolve().parent / "timing_weights.json"

GAP_MIN_S = -0.080   # joins may overlap a little; boundary crossfade eats it
GAP_MAX_S = 0.600
LABEL_MAX_S = 0.8

# artists whose corpus material is speech, not song — used only for
# the calibration stats in train(), never as a model feature
SPOKEN_ARTISTS = frozenset({"Alan Watts", "Jello Biafra"})

FUNCTION_WORDS = frozenset(
    "the a an and or but if of to in on at for with by from as is are "
    "was were be been it its this that i you he she we they me him her "
    "us them my your his our their not no do does did have has had "
    "will would can could should i'm you're don't can't won't it's "
    "that's what when where who how all so just".split())

_VOWELS = set("aeiouy")
_PLOSIVES = set("ptkbdg")


@dataclass
class WordSide:
    """one side of a join: everything features need about a word."""
    lemma: str
    duration_s: float
    confidence: float = 0.8
    rms_db: float | None = None
    syllable_count: int | None = None
    artist: str = ""


def _vowel_count(word: str) -> int:
    return sum(1 for ch in word if ch in _VOWELS)


def _edge_class(word: str, first: bool) -> tuple[float, float]:
    """(starts/ends with vowel, with plosive) for a lemma edge."""
    letters = [c for c in word if c.isalpha()]
    if not letters:
        return 0.0, 0.0
    ch = letters[0] if first else letters[-1]
    return (1.0 if ch in _VOWELS else 0.0,
            1.0 if ch in _PLOSIVES else 0.0)


FEATURE_NAMES = [
    "bias",
    "prev_len", "next_len", "prev_vowels", "next_vowels",
    "prev_syll", "next_syll",
    "prev_logdur", "next_logdur", "dur_ratio",
    "prev_function", "next_function",
    "prev_conf", "next_conf", "prev_rms",
    "prev_end_vowel", "prev_end_plosive",
    "next_start_vowel", "next_start_plosive",
    "same_lemma", "phrase_final", "position_frac",
    "prev_logfreq", "next_logfreq",
]


def features(prev: WordSide, nxt: WordSide, phrase_final: bool = False,
             position_frac: float = 0.5,
             logfreq: dict | None = None) -> np.ndarray:
    """feature vector for one join; same function train + inference."""
    logfreq = logfreq or {}
    pev, pep = _edge_class(prev.lemma, first=False)
    nsv, nsp = _edge_class(nxt.lemma, first=True)
    return np.array([
        1.0,
        len(prev.lemma) / 10.0, len(nxt.lemma) / 10.0,
        _vowel_count(prev.lemma) / 4.0, _vowel_count(nxt.lemma) / 4.0,
        (prev.syllable_count or max(1, _vowel_count(prev.lemma))) / 3.0,
        (nxt.syllable_count or max(1, _vowel_count(nxt.lemma))) / 3.0,
        math.log(max(prev.duration_s, 0.02)),
        math.log(max(nxt.duration_s, 0.02)),
        math.log(max(nxt.duration_s, 0.02) / max(prev.duration_s, 0.02)),
        1.0 if prev.lemma in FUNCTION_WORDS else 0.0,
        1.0 if nxt.lemma in FUNCTION_WORDS else 0.0,
        prev.confidence, nxt.confidence,
        ((prev.rms_db if prev.rms_db is not None else -20.0) + 20.0) / 20.0,
        pev, pep, nsv, nsp,
        1.0 if prev.lemma == nxt.lemma else 0.0,
        1.0 if phrase_final else 0.0,
        position_frac,
        logfreq.get(prev.lemma, 0.0), logfreq.get(nxt.lemma, 0.0),
    ], dtype=np.float64)


# ---------------------------------------------------------------- data

def load_pairs(conn: sqlite3.Connection):
    """consecutive word pairs + labels from the corpus (read-only).

    in-phrase pairs (phrase_final=False) and phrase-boundary pairs
    (last word of a phrase -> first word of the next phrase in the
    same song, gap < 2s, phrase_final=True). returns (pairs, logfreq)
    where pairs are dicts with prev/next WordSide, label_s, song_id.
    """
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """select w.phrase_id, p.song_id, a.name as artist,
                  lower(w.lemma) as lemma, w.start_s, w.end_s,
                  coalesce(w.duration_s, w.end_s - w.start_s) as dur,
                  coalesce(w.confidence, 0.8) as conf,
                  w.rms_db, w.syllable_count
           from word w
           join phrase p on p.id = w.phrase_id
           join artist a on a.id = w.artist_id
           where w.lemma is not null
           order by p.song_id, w.start_s""").fetchall()
    freq: dict[str, int] = {}
    for r in rows:
        freq[r["lemma"]] = freq.get(r["lemma"], 0) + 1
    logfreq = {k: math.log1p(v) / 5.0 for k, v in freq.items()}

    def side(r) -> WordSide:
        return WordSide(lemma=r["lemma"], duration_s=float(r["dur"]),
                        confidence=float(r["conf"]), rms_db=r["rms_db"],
                        syllable_count=r["syllable_count"],
                        artist=r["artist"])

    pairs = []
    # phrase word lists, in song order
    phrases: dict[str, list] = {}
    order: list[str] = []
    for r in rows:
        if r["phrase_id"] not in phrases:
            phrases[r["phrase_id"]] = []
            order.append(r["phrase_id"])
        phrases[r["phrase_id"]].append(r)
    for pid in order:
        ws = phrases[pid]
        for i, (a, b) in enumerate(zip(ws, ws[1:])):
            pairs.append({
                "prev": side(a), "next": side(b),
                "label_s": min(max(b["start_s"] - a["end_s"], 0.0),
                               LABEL_MAX_S),
                "song_id": a["song_id"], "phrase_final": False,
                "position_frac": i / max(1, len(ws) - 1),
            })
    # phrase-boundary pairs: consecutive phrases within a song
    by_song: dict[str, list[str]] = {}
    for pid in order:
        by_song.setdefault(phrases[pid][0]["song_id"], []).append(pid)
    for song_id, pids in by_song.items():
        pids.sort(key=lambda pid: phrases[pid][0]["start_s"])
        for pa, pb in zip(pids, pids[1:]):
            a, b = phrases[pa][-1], phrases[pb][0]
            gap = b["start_s"] - a["end_s"]
            if 0.0 <= gap < 2.0:
                pairs.append({
                    "prev": side(a), "next": side(b),
                    "label_s": min(gap, LABEL_MAX_S),
                    "song_id": song_id, "phrase_final": True,
                    "position_frac": 1.0,
                })
    return pairs, logfreq


def _design(pairs, logfreq):
    X = np.stack([features(p["prev"], p["next"], p["phrase_final"],
                           p["position_frac"], logfreq) for p in pairs])
    y = np.log1p(np.array([p["label_s"] for p in pairs]) * 1000.0)
    return X, y


def train_ridge(X: np.ndarray, y: np.ndarray, lam: float = 10.0):
    """ridge with standardized non-bias columns. returns dict of arrays."""
    mu = X.mean(axis=0); mu[0] = 0.0
    sd = X.std(axis=0); sd[0] = 1.0
    sd[sd < 1e-9] = 1.0
    Z = (X - mu) / sd
    A = Z.T @ Z + lam * np.eye(X.shape[1])
    A[0, 0] -= lam  # don't penalize bias
    w = np.linalg.solve(A, Z.T @ y)
    return {"mu": mu, "sd": sd, "w": w}


def _predict_raw(model, X: np.ndarray) -> np.ndarray:
    """predicted sung gap, seconds."""
    Z = (X - model["mu"]) / model["sd"]
    return np.expm1(np.clip(Z @ model["w"], 0.0, math.log1p(2000.0))) / 1000.0


def train(db_path: Path, out_path: Path = WEIGHTS_PATH) -> dict:
    """train on the corpus db (opened read-only), write weights json,
    return a stats dict (label stats + holdout-by-song mae)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    pairs, logfreq = load_pairs(conn)
    conn.close()
    labels = np.array([p["label_s"] for p in pairs])
    stats = {
        "pairs": len(pairs),
        "phrase_final_pairs": sum(p["phrase_final"] for p in pairs),
        "label_zero_frac": round(float((labels == 0).mean()), 4),
        "label_median_s": round(float(np.median(labels)), 4),
        "label_p90_s": round(float(np.percentile(labels, 90)), 4),
        "label_mean_s": round(float(labels.mean()), 4),
    }
    # spoken-word calibration evidence (see module docstring): if
    # spoken in-phrase gaps ever stop being ~all zero (better word
    # boundaries), fitting speechiness becomes possible — until
    # then these numbers are why it stays asserted.
    spoken = [p for p in pairs if p["prev"].artist in SPOKEN_ARTISTS]
    sp_in = np.array([p["label_s"] for p in spoken
                      if not p["phrase_final"]])
    sp_fin = np.array([p["label_s"] for p in spoken
                       if p["phrase_final"]])
    stats["spoken_pairs"] = len(spoken)
    stats["spoken_in_phrase_zero_frac"] = (
        round(float((sp_in == 0).mean()), 4) if len(sp_in) else None)
    stats["spoken_phrase_final_median_s"] = (
        round(float(np.median(sp_fin)), 4) if len(sp_fin) else None)
    # holdout by song: deterministic hash split, ~20% of songs
    def held(song_id: str) -> bool:
        return int(hashlib.sha256(song_id.encode()).hexdigest()[:8], 16) % 5 == 0
    tr = [p for p in pairs if not held(p["song_id"])]
    te = [p for p in pairs if held(p["song_id"])]
    stats["holdout_pairs"] = len(te)
    if te and tr:
        Xtr, ytr = _design(tr, logfreq)
        Xte, _ = _design(te, logfreq)
        pred = _predict_raw(train_ridge(Xtr, ytr), Xte)
        yte = np.array([p["label_s"] for p in te])
        stats["holdout_mae_s"] = round(float(np.abs(pred - yte).mean()), 4)
        stats["baseline_const0_mae_s"] = round(float(np.abs(yte).mean()), 4)
        stats["baseline_const_median_mae_s"] = round(
            float(np.abs(yte - np.median(
                [p["label_s"] for p in tr])).mean()), 4)
    else:  # tiny corpus: no song landed in holdout
        stats["holdout_mae_s"] = None
    # final model on everything
    X, y = _design(pairs, logfreq)
    model = train_ridge(X, y)
    weights = {
        "version": 1,
        "feature_names": FEATURE_NAMES,
        "mu": model["mu"].tolist(), "sd": model["sd"].tolist(),
        "w": model["w"].tolist(),
        "logfreq": {k: round(v, 4) for k, v in logfreq.items()
                    if v > 0.2},
        "stats": stats,
    }
    out_path.write_text(json.dumps(weights))
    return stats


# ------------------------------------------------------------ inference

_cache: dict = {}


def load_weights(path: Path = WEIGHTS_PATH) -> dict | None:
    if str(path) not in _cache:
        try:
            w = json.loads(Path(path).read_text())
            _cache[str(path)] = {
                "mu": np.array(w["mu"]), "sd": np.array(w["sd"]),
                "w": np.array(w["w"]), "logfreq": w.get("logfreq", {}),
            }
        except (OSError, ValueError, KeyError):
            _cache[str(path)] = None
    return _cache[str(path)]


# punctuation pause added after prev word, seconds at speechiness=1
PUNCT_PAUSE_S = {",": 0.16, ";": 0.20, ":": 0.20,
                 ".": 0.32, "!": 0.30, "?": 0.34, "…": 0.28}


def predict_gap(prev: WordSide, nxt: WordSide, punct: str = "",
                position_frac: float = 0.5, speechiness: float = 1.0,
                rng: random.Random | None = None,
                weights: dict | None = None) -> float:
    """speech-like gap for one join, seconds, clamped.

    shape: floor + speechiness * (scaled sung propensity +
    punctuation pause) + seeded jitter. different-artist joins get a
    small extra beat — a voice change reads as a turn change.
    """
    model = weights if weights is not None else load_weights()
    if model is not None:
        x = features(prev, nxt, phrase_final=bool(punct),
                     position_frac=position_frac,
                     logfreq=model["logfreq"]).reshape(1, -1)
        sung = float(_predict_raw(model, x)[0])
    else:
        # heuristic fallback, same shape: phrase-final and long prev
        # words breathe more
        sung = 0.02 + (0.25 if punct else 0.0) \
            + 0.05 * min(prev.duration_s, 1.0)
    gap = 0.025 + speechiness * (0.55 * sung
                                 + PUNCT_PAUSE_S.get(punct, 0.0))
    if prev.artist and nxt.artist and prev.artist != nxt.artist:
        gap += 0.015 * speechiness
    if rng is not None:
        gap += rng.uniform(-0.012, 0.012) * max(speechiness, 0.3)
    return round(min(max(gap, GAP_MIN_S), GAP_MAX_S), 4)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ransom_note.timing",
        description="train the say-mode gap/timing model on the corpus")
    sub = ap.add_subparsers(dest="cmd", required=True)
    tr = sub.add_parser("train")
    tr.add_argument("--db", type=Path, default=ROOT / "ransom.db")
    tr.add_argument("--out", type=Path, default=WEIGHTS_PATH)
    args = ap.parse_args(argv)
    stats = train(args.db, args.out)
    print(json.dumps(stats, indent=2))
    print(f"weights -> {args.out} (gitignored, corpus-derived)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
