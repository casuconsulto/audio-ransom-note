"""phoneme verification (docs/phoneme-verification.md, spec v0.1).

flag-only: bacalima's timed phoneme inventory (adapter side, no tiling,
no lexicon decoder) is sequence-aligned against each stem's expected
word sequence; per word we store score + flag + bleed/missing evidence.
nothing here moves a boundary, deletes an instance, or touches ranking.

core/adapter boundary: this module is ransom core — alignment, scoring,
flagging, storage. the recognizer lives behind `BacalimaAdapter`, which
hands over a timed phoneme inventory and nothing else. canonicalization
and articulatory costs are bacalima's phonemes module, loaded from its
file (one owner, no drifting copy, and no package __init__ dragging
numpy into core).
"""
from __future__ import annotations

import argparse
import bisect
import csv
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .blobs import BlobStore
from .db import init_db, now_iso

ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "wav2vec2-xlsr-53-espeak-cv-ft-int8"

# ---------------------------------------------------------------------------
# shared phoneme code (bacalima owns it; load the file, don't copy it)
# ---------------------------------------------------------------------------

_phonemes_mod = None


def bacalima_root() -> Path:
    env = os.environ.get("BACALIMA_ROOT")
    if env:
        return Path(env)
    for cand in (Path.home() / "workspace" / "bacalima",
                 ROOT.parent / "bacalima"):
        if (cand / "bacalima" / "phonemes.py").exists():
            return cand
    return Path.home() / "workspace" / "bacalima"


def phonemes_module():
    global _phonemes_mod
    if _phonemes_mod is None:
        path = bacalima_root() / "bacalima" / "phonemes.py"
        if not path.exists():
            raise RuntimeError(
                f"bacalima phonemes module not found at {path} "
                "(set BACALIMA_ROOT)")
        spec = importlib.util.spec_from_file_location(
            "bacalima_phonemes_shared", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _phonemes_mod = mod
    return _phonemes_mod


# ---------------------------------------------------------------------------
# thresholds — PROVISIONAL (dec 21 2026): set from the 24-word proof plus
# the first measured sample run, NOT from hand-labeled calibration.
# oz's ear labels the calibration sample; then these get set for real.
# a flag sorts a review queue; it is not a verdict.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Thresholds:
    ok_score: float = 0.72          # provisional
    mismatch_score: float = 0.55    # provisional: below -> mismatch
    bleed_min_phonemes: int = 2     # provisional: edge phonemes to flag
    bleed_min_conf: float = 0.30    # provisional: mean conf floor
    bleed_core_score: float = 0.55  # provisional: core must be present
    truncated_min_missing_edge: int = 2   # provisional
    truncated_max_score: float = 0.80     # provisional
    truncated_min_matched_frac: float = 0.35  # provisional
    unverifiable_max_conf: float = 0.20   # provisional
    # alignment parameters (also provisional, tuned by calibration)
    indel: float = 0.85             # = bacalima INDEL
    prior_weight: float = 1.5       # cost per second outside stored span
    prior_slack_s: float = 0.05
    prior_cap: float = 1.0          # per phoneme
    band_s: float = 0.5             # hard window around stored span
    max_extra_phonemes: int = 4     # segment length cap over expected


PROVISIONAL = Thresholds()


# ---------------------------------------------------------------------------
# data shapes
# ---------------------------------------------------------------------------

@dataclass
class WordInput:
    id: str
    text: str
    start_s: float
    end_s: float
    pronunciations: list = field(default_factory=list)  # list[tuple[str,...]]


@dataclass
class Observed:
    ipa: str
    start_s: float
    end_s: float
    conf: float = 1.0


@dataclass
class WordResult:
    word_id: str
    text: str
    flag: str
    score: float | None
    core_score: float | None
    expected: tuple
    observed: tuple                 # consumed + attributed bleed, time order
    lead_bleed: tuple = ()
    tail_bleed: tuple = ()
    missing: tuple = ()
    aligned_start_s: float | None = None
    aligned_end_s: float | None = None
    n_pronunciations: int = 0       # closest-of-N bias, recorded
    chosen_pronunciation: int | None = None
    consumed_obs: tuple = ()        # observed indices assigned to this word
    mean_conf: float | None = None


# ---------------------------------------------------------------------------
# expected pronunciations: ipa-repo dictionary lookup (not a search)
# ---------------------------------------------------------------------------

def normalize_word(text: str) -> str:
    return re.sub(r"[^a-z']", "", (text or "").lower()).strip("'")


class PronunciationLexicon:
    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path or os.environ.get(
            "IPA_REPO_DB", Path.home() / "workspace" / "ipa-repo" / "repo.db"))
        self._conn = None
        self._cache: dict[str, list] = {}

    def _connect(self):
        if self._conn is None:
            if not self.db_path.exists():
                raise RuntimeError(f"ipa-repo db not found at {self.db_path} "
                                   "(set IPA_REPO_DB)")
            self._conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True)
        return self._conn

    def lookup(self, text: str) -> list:
        """english pronunciations, canonical, deduped, capped at 4."""
        word = normalize_word(text)
        if word in self._cache:
            return self._cache[word]
        pm = phonemes_module()
        forms = [word]
        if word.endswith("'s"):
            forms.append(word[:-2])
        if word.endswith("in'"):
            forms.append(word[:-3] + "ing")
        prons: list = []
        for form in forms:
            # indexed lookup only: lower(word)=? full-scans 974k
            # entries (~66s/word measured dec 21); word=? is 0.01s
            rows = self._connect().execute(
                "select phoneme_str from entries "
                "where language='en' and word in (?,?) order by variant",
                (form, form.capitalize())).fetchall()
            for (ps,) in rows:
                canon = pm.canonical_seq(ps.split())
                if canon and canon not in prons:
                    prons.append(canon)
            if prons:
                break
        prons = prons[:4]
        self._cache[word] = prons
        return prons


# ---------------------------------------------------------------------------
# local alignment (one word's expected vs one observed segment)
# ---------------------------------------------------------------------------

def _local_ops(pm, expected: tuple, segment: list, indel: float):
    """edit alignment with backtrack. ops: (kind, exp_i|None, seg_i|None)
    kind in match|sub|del|ins. match = sub_cost 0."""
    n, m = len(expected), len(segment)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i * indel
    for j in range(1, m + 1):
        dp[0][j] = j * indel
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i][j] = min(
                dp[i - 1][j] + indel,
                dp[i][j - 1] + indel,
                dp[i - 1][j - 1] + pm.sub_cost(expected[i - 1],
                                               segment[j - 1].ipa))
    ops = []
    i, j = n, m
    while i or j:
        if i and j and abs(dp[i][j] - (dp[i - 1][j - 1] + pm.sub_cost(
                expected[i - 1], segment[j - 1].ipa))) < 1e-9:
            kind = "match" if expected[i - 1] == segment[j - 1].ipa else "sub"
            ops.append((kind, i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i and abs(dp[i][j] - (dp[i - 1][j] + indel)) < 1e-9:
            ops.append(("del", i - 1, None))
            i -= 1
        else:
            ops.append(("ins", None, j - 1))
            j -= 1
    ops.reverse()
    return dp[n][m], ops


# ---------------------------------------------------------------------------
# sequence alignment: words (with span priors) vs timed phoneme stream
# ---------------------------------------------------------------------------

def align_words(words: list, observed: list,
                th: Thresholds = PROVISIONAL) -> list:
    """DP over (word, observed-index). each observed phoneme is consumed
    by at most one word or skipped (unassigned); skipped phonemes that
    fall inside a word's stored span are attributed back as bleed, which
    is how neighbour sound inside a cut gets named. stored spans are a
    soft prior (cost grows outside the span) inside a hard time band,
    so alignment cannot drift a phrase to find a prettier match."""
    pm = phonemes_module()
    _sub_cache: dict = {}

    def sub_cost(a, b):
        key = (a, b)
        v = _sub_cache.get(key)
        if v is None:
            v = pm.sub_cost(a, b)
            _sub_cache[key] = v
        return v

    def edit_dist(expected, seg_ipa):
        # same recurrence as bacalima edit_distance, cached sub_costs;
        # alignment DP calls this ~1000x/word, function-call cost matters
        prev = [j * th.indel for j in range(len(seg_ipa) + 1)]
        for i, ta in enumerate(expected, 1):
            cur = [i * th.indel] + [0.0] * len(seg_ipa)
            for j, tb in enumerate(seg_ipa, 1):
                cur[j] = min(prev[j] + th.indel, cur[j - 1] + th.indel,
                             prev[j - 1] + sub_cost(ta, tb))
            prev = cur
        return prev[-1]

    obs_starts = [o.start_s for o in observed]
    n_obs = len(observed)

    def prior(word, o):
        if o.start_s < word.start_s - th.prior_slack_s:
            d = (word.start_s - th.prior_slack_s) - o.start_s
        elif o.start_s > word.end_s + th.prior_slack_s:
            d = o.start_s - (word.end_s + th.prior_slack_s)
        else:
            return 0.0
        return min(th.prior_cap, th.prior_weight * d)

    # layer: dict obs_index -> (cost, backpointer)
    # backpointer: (prev_index, seg_start, seg_end, pron_index) for the
    # word that produced this layer; skips are folded into seg_start.
    layer = {0: (0.0, None)}
    layers = [layer]
    for word in words:
        lo = bisect.bisect_left(obs_starts, word.start_s - th.band_s)
        hi = bisect.bisect_right(obs_starts, word.end_s + th.band_s)
        # skip-closure: reaching index j from any earlier index costs
        # indel per skipped phoneme. collapse entries below the window.
        starts: dict[int, tuple] = {}
        for j, (cost, _) in layer.items():
            if j <= hi:
                c = cost + max(0, lo - j) * th.indel
                jj = max(j, lo)
                if jj not in starts or c < starts[jj][0]:
                    starts[jj] = (c, j)
        # propagate skips inside the window
        for j in range(lo, hi + 1):
            if j in starts:
                c, src = starts[j]
                if j + 1 <= hi and (j + 1 not in starts
                                    or c + th.indel < starts[j + 1][0]):
                    starts[j + 1] = (c + th.indel, src)
        new_layer: dict[int, tuple] = {}
        prons = word.pronunciations
        for j, (base_cost, src) in starts.items():
            if j < n_obs and observed[j].start_s > word.end_s + 0.1:
                continue  # a word's segment cannot start after it ended
            if j < n_obs and observed[j].start_s < word.start_s - 0.4:
                continue  # lead bleed beyond 0.4s is the neighbour's
            if not prons:
                # unverifiable: consume nothing; observed phonemes in
                # its span stay unassigned (attributed later as mirror)
                if j not in new_layer or base_cost < new_layer[j][0]:
                    new_layer[j] = (base_cost, (src, j, j, None))
                continue
            for pi, pron in enumerate(prons):
                max_len = min(len(pron) + th.max_extra_phonemes, hi - j)
                min_len = 0  # heavy truncation can leave almost nothing
                for seg_len in range(min_len, max_len + 1):
                    seg = observed[j:j + seg_len]
                    dist = edit_dist(pron, tuple(o.ipa for o in seg))
                    cost = base_cost + dist + sum(
                        prior(word, o) for o in seg)
                    k = j + seg_len
                    if k not in new_layer or cost < new_layer[k][0]:
                        new_layer[k] = (cost, (src, j, k, pi))
        if not new_layer:  # band empty and no entry: keep cheapest entry
            # pi must stay a valid pronunciation index when the word has
            # pronunciations (empty segment, scored as heard-nothing);
            # None is reserved for unverifiable words. Aretha "Think"
            # dec 22: alignment drift emptied a layer and pi=None
            # crashed the whole stem in results.
            j, (cost, _) = min(layer.items(), key=lambda kv: kv[1][0])
            new_layer = {j: (cost, (j, j, j, 0 if prons else None))}
        layers.append(new_layer)
        layer = new_layer

    # backtrack from cheapest end (remaining phonemes skipped)
    end_j, _ = min(layer.items(),
                   key=lambda kv: kv[1][0] + (n_obs - kv[0]) * th.indel)
    assignments = [None] * len(words)  # (seg_start, seg_end, pron_index)
    j = end_j
    for wi in range(len(words) - 1, -1, -1):
        _, (src, seg_start, seg_end, pi) = layers[wi + 1][j]
        assignments[wi] = (seg_start, seg_end, pi)
        j = src

    consumed_by = {}
    for wi, (s, e, _) in enumerate(assignments):
        for oi in range(s, e):
            consumed_by[oi] = wi

    results = []
    for wi, word in enumerate(words):
        seg_start, seg_end, pi = assignments[wi]
        segment = observed[seg_start:seg_end]
        if not word.pronunciations:
            in_span = [o for o in observed
                       if word.start_s <= o.start_s < word.end_s]
            results.append(WordResult(
                word_id=word.id, text=word.text, flag="unverifiable",
                score=None, core_score=None, expected=(),
                observed=tuple(o.ipa for o in in_span),
                aligned_start_s=in_span[0].start_s if in_span else None,
                aligned_end_s=in_span[-1].end_s if in_span else None,
                n_pronunciations=0, chosen_pronunciation=None,
                consumed_obs=tuple(range(seg_start, seg_end)),
                mean_conf=(sum(o.conf for o in in_span) / len(in_span)
                           if in_span else None)))
            continue
        pron = word.pronunciations[pi]
        _, ops = _local_ops(pm, pron, segment, th.indel)
        matched_seg = [segment[si] for kind, _, si in ops
                       if kind in ("match", "sub")]
        first_match = next((si for kind, _, si in ops
                            if kind in ("match", "sub")), None)
        last_match = next((si for kind, _, si in reversed(ops)
                           if kind in ("match", "sub")), None)
        lead, tail, missing = [], [], []
        missing_initial = missing_final = 0
        seen_match = False
        for kind, ei, si in ops:
            if kind in ("match", "sub"):
                seen_match = True
            elif kind == "ins":
                if first_match is None or si < first_match:
                    lead.append(segment[si])
                elif si > last_match:
                    tail.append(segment[si])
                # internal insertions: in observed/score, not bleed
            elif kind == "del":
                missing.append(pron[ei])
                if not seen_match:
                    missing_initial += 1
        # deletions after the last match/sub
        trailing = 0
        for kind, _, _ in reversed(ops):
            if kind == "del":
                trailing += 1
            elif kind in ("match", "sub"):
                break
        missing_final = trailing
        if first_match is None:
            missing_initial = len(pron)
            missing_final = 0

        # bleed attribution: phonemes inside the stored span that this
        # word did not consume — unassigned, or consumed by a neighbour.
        # they are inside the cut either way; that is the bleed class.
        aligned_start = matched_seg[0].start_s if matched_seg else None
        aligned_end = matched_seg[-1].end_s if matched_seg else None
        attributed = []
        for oi, o in enumerate(observed):
            if seg_start <= oi < seg_end:
                continue
            if not (word.start_s + 0.04 <= o.start_s < word.end_s - 0.04):
                continue
            if aligned_start is not None and o.start_s < aligned_start:
                lead.append(o)
                attributed.append(o)
            elif aligned_end is not None and o.start_s >= aligned_end:
                tail.append(o)
                attributed.append(o)
            elif aligned_start is None:
                attributed.append(o)
        lead.sort(key=lambda o: o.start_s)
        tail.sort(key=lambda o: o.start_s)
        observed_all = sorted(segment + attributed,
                              key=lambda o: o.start_s)
        dist = pm.edit_distance(pron, tuple(o.ipa for o in observed_all))
        score = max(0.0, 1 - dist / max(len(pron), len(observed_all), 1))
        core_seg = [o for o in segment if o not in lead and o not in tail]
        core_dist = pm.edit_distance(pron, tuple(o.ipa for o in core_seg))
        core_score = max(0.0, 1 - core_dist
                         / max(len(pron), len(core_seg), 1))
        matched_frac = (len(matched_seg) / len(pron)) if pron else 0.0
        recognizable = sum(
            1 for kind, ei, si in ops if kind in ("match", "sub")
            and pm.sub_cost(pron[ei], segment[si].ipa) <= 0.55)
        recognizable_frac = recognizable / len(pron) if pron else 0.0
        mean_conf = (sum(o.conf for o in observed_all) / len(observed_all)
                     if observed_all else None)

        flag = _flag(th, pron, score, core_score, lead, tail,
                     missing_initial, missing_final, matched_frac,
                     mean_conf, bool(observed_all), recognizable_frac)
        results.append(WordResult(
            word_id=word.id, text=word.text, flag=flag,
            score=round(score, 4), core_score=round(core_score, 4),
            expected=pron,
            observed=tuple(o.ipa for o in observed_all),
            lead_bleed=tuple(o.ipa for o in lead),
            tail_bleed=tuple(o.ipa for o in tail),
            missing=tuple(missing),
            aligned_start_s=aligned_start, aligned_end_s=aligned_end,
            n_pronunciations=len(word.pronunciations),
            chosen_pronunciation=pi,
            consumed_obs=tuple(range(seg_start, seg_end)),
            mean_conf=round(mean_conf, 4) if mean_conf is not None else None))
    return results


def _flag(th, pron, score, core_score, lead, tail, missing_initial,
          missing_final, matched_frac, mean_conf, has_observed,
          recognizable_frac=0.0):
    """provisional thresholds — see Thresholds. order matters: bleed
    with a present core outranks the low score the bleed itself caused
    (moon: perfect word + tail, score 0.57, flag is bleed-tail)."""
    if not has_observed or (mean_conf is not None
                            and mean_conf < th.unverifiable_max_conf
                            and score < th.mismatch_score):
        # recognizer heard nothing usable; that is not evidence
        # against the cut (purple-type sung false alarms land in
        # mismatch instead when *something* was heard)
        if not has_observed:
            return "mismatch" if len(pron) > 2 else "unverifiable"
    def bleed_ok(edge):
        return (len(edge) >= th.bleed_min_phonemes
                and sum(o.conf for o in edge) / len(edge)
                >= th.bleed_min_conf
                and core_score >= th.bleed_core_score)
    lead_b, tail_b = bleed_ok(lead), bleed_ok(tail)
    if lead_b and tail_b:
        return "bleed-lead" if len(lead) >= len(tail) else "bleed-tail"
    if lead_b:
        return "bleed-lead"
    if tail_b:
        return "bleed-tail"
    # truncated: an edge is missing but the rest of the word is
    # recognizably there (philosopher). purple-type recognizer
    # failure has almost nothing recognizable -> mismatch below.
    if ((missing_initial or missing_final)
            and score <= th.truncated_max_score
            and recognizable_frac >= 0.5
            and (missing_initial + missing_final
                 >= th.truncated_min_missing_edge or score <= 0.65)):
        return "truncated"
    if score >= th.ok_score:
        return "ok"
    if len(pron) <= 2 and matched_frac > 0 and core_score >= 0.5:
        # short words: scores are coarse, neighbours dominate
        # (spec open question; provisional: bleed flags only above)
        return "ok"
    if score < th.mismatch_score:
        return "mismatch"
    # between mismatch and ok with no cleaner explanation: the honest
    # provisional call is mismatch — it sorts into the review queue
    # where oz's ear decides, rather than passing silently.
    return "mismatch"


# ---------------------------------------------------------------------------
# adapter: bacalima inventory only, subprocess in its venv (core stays
# stdlib; the model never loads in this process unless asked)
# ---------------------------------------------------------------------------

class BacalimaAdapter:
    """audio path -> {model, model_sha256, phonemes:[{ipa,start_ms,
    end_ms,conf}]}. no tiling, no lexicon, no spelling crosses here."""

    def __init__(self, python: Path | None = None,
                 root: Path | None = None):
        self.python = Path(python or os.environ.get(
            "RANSOM_PHONEME_PYTHON",
            Path.home() / "workspace" / ".venv-transcribe" / "bin" / "python"))
        if not self.python.exists():
            self.python = Path(sys.executable)
        self.root = Path(root) if root else bacalima_root()

    def __call__(self, audio_path: Path) -> dict:
        worker = Path(__file__).parent / "_phoneme_worker.py"
        out = Path(audio_path).with_suffix(".phonemes.json")
        tmp_out = Path(os.environ.get("TMPDIR", "/tmp")) / (
            f"ransom-phonemes-{os.getpid()}-{int(time.time()*1000)}.json")
        proc = subprocess.run(
            [str(self.python), str(worker), str(audio_path),
             str(tmp_out), str(self.root)],
            capture_output=True, text=True, timeout=3600)
        if proc.returncode != 0:
            raise RuntimeError(
                f"phoneme adapter failed rc={proc.returncode}: "
                f"{proc.stderr[-2000:]}")
        data = json.loads(tmp_out.read_text())
        tmp_out.unlink(missing_ok=True)
        return data


# ---------------------------------------------------------------------------
# storage + stem verification
# ---------------------------------------------------------------------------

VERIFICATION_SCHEMA = """
create table if not exists word_verification (
  word_id text not null,
  model text not null,
  model_sha256 text not null,
  run_at text not null,
  expected_phonemes text,
  observed_phonemes text,
  score real,
  flag text not null,
  lead_bleed text, tail_bleed text, missing text,
  aligned_start_s real, aligned_end_s real,
  primary key (word_id, model_sha256)
);
create index if not exists idx_word_verification_flag
  on word_verification(flag, score);
create index if not exists idx_word_stem_start on word(stem_id, start_s);
"""


def ensure_verification_schema(conn) -> None:
    conn.executescript(VERIFICATION_SCHEMA)
    conn.commit()


def stem_audio_path(conn, blobs: BlobStore, stem_row) -> Path:
    row = conn.execute("select ext from blob where sha256=?",
                       (stem_row["blob_sha256"],)).fetchone()
    if row is not None:
        return blobs.path_for(stem_row["blob_sha256"], row["ext"])
    return next(blobs.root.glob(stem_row["blob_sha256"] + ".*"))


def verify_stem(conn, stem_id: str, blobs: BlobStore, adapter,
                lexicon: PronunciationLexicon,
                th: Thresholds = PROVISIONAL) -> dict:
    """one recognizer pass over the vocal stem, align, store. writes
    are one transaction per stem: failure costs this stem only.
    flag-only — word boundaries/ranking/coverage are never touched;
    word.phonemes is filled as the observed-sequence mirror."""
    ensure_verification_schema(conn)
    stem = conn.execute("select * from stem where id=?",
                        (stem_id,)).fetchone()
    if stem is None:
        raise ValueError(f"no stem {stem_id}")
    rows = conn.execute(
        "select id, text, lemma, start_s, end_s from word "
        "where stem_id=? order by start_s", (stem_id,)).fetchall()
    words = [WordInput(id=r["id"], text=r["lemma"] or r["text"],
                       start_s=r["start_s"], end_s=r["end_s"],
                       pronunciations=lexicon.lookup(r["lemma"] or r["text"]))
             for r in rows]
    audio_path = stem_audio_path(conn, blobs, stem)
    t0 = time.time()
    inventory = adapter(audio_path)
    adapter_s = time.time() - t0
    observed = [Observed(ipa=p["ipa"], start_s=p["start_ms"] / 1000,
                         end_s=p["end_ms"] / 1000, conf=p["conf"])
                for p in inventory["phonemes"]]
    t1 = time.time()
    results = align_words(words, observed, th)
    align_s = time.time() - t1
    run_at = now_iso()
    with conn:
        for r in results:
            conn.execute(
                "insert or replace into word_verification values "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r.word_id, inventory.get("model", MODEL_NAME),
                 inventory["model_sha256"], run_at,
                 " ".join(r.expected) or None,
                 " ".join(r.observed) or None,
                 r.score, r.flag,
                 " ".join(r.lead_bleed) or None,
                 " ".join(r.tail_bleed) or None,
                 " ".join(r.missing) or None,
                 r.aligned_start_s, r.aligned_end_s))
            conn.execute("update word set phonemes=? where id=?",
                         (" ".join(r.observed) or None, r.word_id))
    flags = Counter(r.flag for r in results)
    return {"stem_id": stem_id, "words": len(results),
            "observed_phonemes": len(observed),
            "duration_s": stem["duration_s"],
            "adapter_s": round(adapter_s, 2), "align_s": round(align_s, 2),
            "flags": dict(flags), "model_sha256": inventory["model_sha256"]}


def stem_verified(conn, stem_id: str, model_sha256: str | None) -> bool:
    ensure_verification_schema(conn)
    total = conn.execute("select count(*) from word where stem_id=?",
                         (stem_id,)).fetchone()[0]
    if total == 0:
        return True
    if model_sha256:
        done = conn.execute(
            "select count(*) from word_verification v join word w "
            "on w.id=v.word_id where w.stem_id=? and v.model_sha256=?",
            (stem_id, model_sha256)).fetchone()[0]
    else:
        done = conn.execute(
            "select count(distinct v.word_id) from word_verification v "
            "join word w on w.id=v.word_id where w.stem_id=?",
            (stem_id,)).fetchone()[0]
    return done >= total


# ---------------------------------------------------------------------------
# backfill sweep: resumable, checkpointed per stem, spoken first
# ---------------------------------------------------------------------------

def sweep(conn, blobs: BlobStore, adapter, lexicon, limit=None,
          artist=None, stem_ids=None, force=False, spoken_first=True,
          log=print) -> dict:
    """stem by stem; each stem commits before the next starts, a
    failure is recorded in ingest_stage and costs that stem only.
    already-verified stems skip (resume = run it again)."""
    ensure_verification_schema(conn)
    query = ("select s.id, s.duration_s, s.separation_json, so.external_id, "
             "a.name as artist, so.title from stem s "
             "join song so on so.id=s.song_id "
             "join artist a on a.id=so.artist_id where s.kind='vocal'")
    params = []
    if artist:
        query += " and a.name=?"
        params.append(artist)
    if stem_ids:
        query += f" and s.id in ({','.join('?' * len(stem_ids))})"
        params += list(stem_ids)
    rows = conn.execute(query, params).fetchall()
    def sort_key(r):
        spoken = 0 if (r["separation_json"]
                       and '"none"' in r["separation_json"]) else 1
        return (spoken if spoken_first else 0, r["duration_s"] or 0)
    rows.sort(key=sort_key)
    done = skipped = failed = 0
    total_audio = total_wall = 0.0
    flag_totals = Counter()
    failures = []
    for row in rows:
        if limit is not None and done + failed >= limit:
            break
        if not force and stem_verified(conn, row["id"], None):
            skipped += 1
            continue
        t0 = time.time()
        try:
            stats = verify_stem(conn, row["id"], blobs, adapter, lexicon)
        except Exception as e:  # failure costs one stem, sweep continues
            failed += 1
            failures.append({"stem_id": row["id"], "artist": row["artist"],
                             "title": row["title"], "error": str(e)[:300]})
            if row["external_id"]:
                conn.execute(
                    "insert or replace into ingest_stage values "
                    "(?, 'verify', 'failed', ?, ?, ?, ?)",
                    (row["external_id"],
                     json.dumps({"error": str(e)[:500], "stem_id": row["id"]}),
                     now_iso(), now_iso(), time.time() - t0))
                conn.commit()
            log(f"  FAILED {row['artist']} — {row['title']}: {e}")
            continue
        wall = time.time() - t0
        done += 1
        total_audio += row["duration_s"] or 0
        total_wall += wall
        flag_totals.update(stats["flags"])
        if row["external_id"]:
            conn.execute(
                "insert or replace into ingest_stage values "
                "(?, 'verify', 'done', ?, ?, ?, ?)",
                (row["external_id"], json.dumps(stats),
                 now_iso(), now_iso(), wall))
            conn.commit()
        log(f"  {row['artist']} — {row['title']}: {stats['words']} words "
            f"{stats['flags']} in {wall:.1f}s "
            f"({(row['duration_s'] or 0):.0f}s audio)")
    return {"done": done, "skipped": skipped, "failed": failed,
            "audio_s": round(total_audio, 1), "wall_s": round(total_wall, 1),
            "wall_per_audio_s": (round(total_wall / total_audio, 3)
                                 if total_audio else None),
            "flags": dict(flag_totals), "failures": failures}


# ---------------------------------------------------------------------------
# review queue + calibration sample
# ---------------------------------------------------------------------------

def review_queue(conn, flag=None, word=None, limit=50) -> list:
    ensure_verification_schema(conn)
    query = ("select v.flag, v.score, w.text, w.lemma, w.start_s, w.end_s, "
             "w.id as word_id, w.stem_id, a.name as artist, so.title, "
             "v.expected_phonemes, v.observed_phonemes, v.lead_bleed, "
             "v.tail_bleed, v.missing, v.aligned_start_s, v.aligned_end_s "
             "from word_verification v join word w on w.id=v.word_id "
             "join artist a on a.id=w.artist_id "
             "join phrase p on p.id=w.phrase_id "
             "join song so on so.id=p.song_id where 1=1")
    params = []
    if flag:
        query += " and v.flag=?"
        params.append(flag)
    if word:
        query += " and lower(w.lemma)=?"
        params.append(word.lower())
    query += " order by v.score asc limit ?"
    params.append(limit)
    return [dict(r) for r in conn.execute(query, params)]


def render_cut(conn, blobs: BlobStore, row: dict, out_path: Path,
               pad_s: float = 0.15) -> Path:
    """isolated cut for oz's ear: stored span plus a little context.
    the span itself is never modified — this is a listening copy."""
    stem = conn.execute("select * from stem where id=?",
                        (row["stem_id"],)).fetchone()
    src = stem_audio_path(conn, blobs, stem)
    start = max(0.0, row["start_s"] - pad_s)
    end = row["end_s"] + pad_s
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-to", str(end),
         "-i", str(src), "-ac", "1", "-ar", "16000", str(out_path)],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg cut failed: {proc.stderr[-500:]}")
    return out_path


def calibration_sample(conn, blobs: BlobStore, out_dir: Path,
                       per_flag: int = 25, render_cuts: bool = True) -> dict:
    """stratified flagged+ok sample for oz to label by ear. evenly
    spaced across each flag's score range (deterministic), isolated
    cuts rendered beside a manifest with a blank label field."""
    ensure_verification_schema(conn)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    flags = [r[0] for r in conn.execute(
        "select distinct flag from word_verification order by flag")]
    manifest = []
    for flag in flags:
        rows = review_queue(conn, flag=flag, limit=100000)
        if len(rows) > per_flag:
            step = len(rows) / per_flag
            rows = [rows[int(i * step)] for i in range(per_flag)]
        for i, row in enumerate(rows):
            entry = {k: row[k] for k in
                     ("flag", "score", "text", "lemma", "artist", "title",
                      "start_s", "end_s", "word_id", "stem_id",
                      "expected_phonemes", "observed_phonemes",
                      "lead_bleed", "tail_bleed", "missing")}
            entry["label"] = ""  # oz: ok | bleed | truncated | mislabel | sung-false-alarm
            if render_cuts:
                entry["cut"] = str(Path("cuts") / (
                    f"{flag}-{i:03d}-{normalize_word(row['text'])}.wav"))
            entry["_row"] = row
            manifest.append(entry)
    # manifest first: partial progress — a killed cut render still
    # leaves the sample list (keep partial progress, always)
    def write_manifest():
        clean = [{k: v for k, v in m.items() if k != "_row"}
                 for m in manifest]
        (out_dir / "manifest.json").write_text(
            json.dumps(clean, indent=1, ensure_ascii=False))
        with open(out_dir / "manifest.csv", "w", newline="") as f:
            writer = csv.DictWriter(
                f, fieldnames=["flag", "score", "text", "artist", "title",
                               "start_s", "expected_phonemes",
                               "observed_phonemes", "lead_bleed",
                               "tail_bleed", "missing", "cut", "label"],
                extrasaction="ignore")
            writer.writeheader()
            writer.writerows(clean)
    write_manifest()
    if render_cuts:
        for entry in manifest:
            try:
                render_cut(conn, blobs, entry["_row"],
                           out_dir / entry["cut"])
            except Exception as e:
                entry["cut_error"] = str(e)[:200]
        write_manifest()
    for entry in manifest:
        entry.pop("_row", None)
    return {"sampled": len(manifest),
            "by_flag": dict(Counter(m["flag"] for m in manifest)),
            "out_dir": str(out_dir)}


# ---------------------------------------------------------------------------
# cli
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="phoneme verification (flag-only, no tiling)")
    ap.add_argument("--db", default=str(ROOT / "ransom.db"))
    ap.add_argument("--blobs", default=str(ROOT / "blobs"))
    ap.add_argument("--ipa-db", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sw = sub.add_parser("sweep", help="resumable backfill over vocal stems")
    sw.add_argument("--limit", type=int)
    sw.add_argument("--artist")
    sw.add_argument("--stem-id", action="append", dest="stem_ids")
    sw.add_argument("--force", action="store_true")
    sw.add_argument("--sung-first", action="store_true")
    st = sub.add_parser("stem", help="verify one stem by id")
    st.add_argument("stem_id")
    rv = sub.add_parser("review", help="flagged instances, worst first")
    rv.add_argument("--flag")
    rv.add_argument("--word")
    rv.add_argument("--limit", type=int, default=50)
    rv.add_argument("--json", action="store_true")
    rv.add_argument("--cuts-dir", help="render isolated cuts here")
    cal = sub.add_parser("calibration",
                         help="stratified sample + cuts for oz to label")
    cal.add_argument("--out", required=True)
    cal.add_argument("--per-flag", type=int, default=25)
    cal.add_argument("--no-cuts", action="store_true")
    sub.add_parser("status", help="flag distribution + coverage")
    args = ap.parse_args(argv)

    conn = init_db(Path(args.db))
    ensure_verification_schema(conn)
    blobs = BlobStore(Path(args.blobs))

    if args.cmd == "status":
        total = conn.execute("select count(*) from word").fetchone()[0]
        verified = conn.execute(
            "select count(distinct word_id) from word_verification"
        ).fetchone()[0]
        print(f"words {total} verified {verified} "
              f"({verified / max(total, 1):.1%})")
        for flag, n in conn.execute(
                "select flag, count(*) from word_verification "
                "group by flag order by count(*) desc"):
            print(f"  {flag:14} {n}")
        return 0
    if args.cmd == "review":
        rows = review_queue(conn, flag=args.flag, word=args.word,
                            limit=args.limit)
        if args.cuts_dir:
            for i, row in enumerate(rows):
                cut = Path(args.cuts_dir) / (
                    f"{i:03d}-{row['flag']}-"
                    f"{normalize_word(row['text'])}.wav")
                render_cut(conn, blobs, row, cut)
                row["cut"] = str(cut)
        if args.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
        else:
            for r in rows:
                print(f"{r['flag']:14} {r['score']} {r['text']!r} "
                      f"{r['artist']} — {r['title']} @{r['start_s']:.2f}s "
                      f"exp[{r['expected_phonemes']}] "
                      f"obs[{r['observed_phonemes']}]"
                      + (f" lead[{r['lead_bleed']}]" if r["lead_bleed"] else "")
                      + (f" tail[{r['tail_bleed']}]" if r["tail_bleed"] else "")
                      + (f" missing[{r['missing']}]" if r["missing"] else ""))
        return 0
    if args.cmd == "calibration":
        print(json.dumps(calibration_sample(
            conn, blobs, Path(args.out), per_flag=args.per_flag,
            render_cuts=not args.no_cuts), indent=1))
        return 0
    adapter = BacalimaAdapter()
    lexicon = PronunciationLexicon(
        Path(args.ipa_db) if args.ipa_db else None)
    if args.cmd == "stem":
        print(json.dumps(verify_stem(conn, args.stem_id, blobs, adapter,
                                     lexicon), indent=1))
        return 0
    if args.cmd == "sweep":
        result = sweep(conn, blobs, adapter, lexicon, limit=args.limit,
                       artist=args.artist, stem_ids=args.stem_ids,
                       force=args.force,
                       spoken_first=not args.sung_first)
        print(json.dumps(result, indent=1))
        return 1 if result["failed"] and not result["done"] else 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
