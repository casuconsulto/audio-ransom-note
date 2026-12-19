"""ransom-mode driver: type a sentence, hear the corpus say what it can.

usage:
  python3 -m ransom_note.say "we never love the money"
  python3 -m ransom_note.say --dry-run "the refrigerator is full of photosynthesis"
  python3 -m ransom_note.say --gap 0.05 --seed 7 --artist Glorb "i got money"

oz's rule (dec 12, 2026): words the corpus doesn't have are silently
skipped in the audio — the sentence just comes out with holes in it,
which is the ransom-note aesthetic — but they are listed in the
terminal report afterwards with the sentence's coverage %, so the
vocabulary gets learned by driving it. see coverage.py for the full
"what can this corpus say" report.

instance ranking (best first, all deterministic given --seed):
  quality floor first (oz dec 13 2026): if any instance has
  confidence >= 0.45 and a plausible duration for the word, instances
  below that floor are excluded outright; if none clear it, all stay.
  score = confidence
        - duration-sanity penalty (core wildly longer/shorter than the
          word's length suggests — whisper boundaries lie sometimes,
          e.g. a 5.7s "the"; those instances rank last, never chosen
          while a sane one exists)
        - same-song-as-previous-word penalty (artist variety; smaller
          penalty for same artist, different song)
        - exact-instance-reuse penalty within one sentence
        - feedback flags (oz dec 13 2026, flags.py): an instance
          whose latest verdict is 'wrong' is excluded outright while
          any unflagged instance exists; if ALL instances are
          'wrong', the pool stays and each takes a per-flag penalty
          (least-flagged wins, choice marked flagged_fallback).
          'cut_off' demotes, 'great' boosts.
        + --artist bias bonus
        + seeded jitter (only when --seed != 0; magnitude small enough
          to shuffle near-ties, not to pick garbage)
ties break by word id, so same input + same seed = same edl = same
render hash, every time.

lookup normalization: lowercase, curly apostrophes folded, surrounding
punctuation stripped, hyphens split. apostrophe-insensitive fallback:
"dont" finds "don't", "im" finds "i'm". no stemming — "loved" does not
find "love", because the audio would say the wrong word.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import db as dbmod
from .edl import ENGINES, Edl, Event, resolve

ROOT = Path(__file__).resolve().parent.parent

_TOKEN_RE = re.compile(
    r"\$?\d[\d,]*(?:\.\d+)?(?:st|nd|rd|th)?%?"
    r"|'?[a-z]+(?:'[a-z]+)*'?")
_PUNCT_RE = re.compile(r"([,;:.!?…]+)")

_ONES = ["zero", "one", "two", "three", "four", "five", "six",
         "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
         "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty",
         "seventy", "eighty", "ninety"]
_ORDINAL_IRREGULAR = {"one": "first", "two": "second",
                      "three": "third", "five": "fifth",
                      "eight": "eighth", "nine": "ninth",
                      "twelve": "twelfth"}


def _int_to_words(n: int) -> list[str]:
    if n >= 1_000_000_000:  # absurd: read digits
        return [_ONES[int(d)] for d in str(n)]
    words = []
    for scale, name in ((1_000_000, "million"), (1_000, "thousand")):
        if n >= scale:
            words += _int_to_words(n // scale) + [name]
            n %= scale
    if n >= 100:
        words += [_ONES[n // 100], "hundred"]
        n %= 100
    if n >= 20:
        words.append(_TENS[n // 10])
        n %= 10
    if n or not words:
        words.append(_ONES[n])
    return words


def _ordinal_word(word: str) -> str:
    if word in _ORDINAL_IRREGULAR:
        return _ORDINAL_IRREGULAR[word]
    if word.endswith("y"):
        return word[:-1] + "ieth"
    return word + "th"


def _expand_number(tok: str) -> list[str]:
    """numbers to word tokens (oz dec 18 2026): integers, decimals
    point-form, ordinals (1st -> first), percent, money. years
    read as plain integers (2026 -> two thousand twenty six) —
    documented default, no year-form guessing."""
    money = tok.startswith("$")
    tok = tok.lstrip("$")
    percent = tok.endswith("%")
    tok = tok.rstrip("%")
    ordinal = bool(re.search(r"(st|nd|rd|th)$", tok))
    if ordinal:
        tok = re.sub(r"(st|nd|rd|th)$", "", tok)
    tok = tok.replace(",", "")
    if "." in tok:
        whole, frac = tok.split(".", 1)
        words = _int_to_words(int(whole or 0))
        if money:
            cents = int((frac + "00")[:2])
            words += ["dollar" if whole == "1" else "dollars"]
            if cents:
                words += _int_to_words(cents) + [
                    "cent" if cents == 1 else "cents"]
        else:
            words += ["point"] + [_ONES[int(d)] for d in frac]
    else:
        words = _int_to_words(int(tok))
        if money:
            words += ["dollar" if tok == "1" else "dollars"]
    if ordinal and words:
        words[-1] = _ordinal_word(words[-1])
    if percent:
        words.append("percent")
    return words


def normalize_text(text: str) -> str:
    """lowercase, accent-fold (beyoncé -> beyonce), curly
    apostrophes, & -> and, hyphens split, minus before a digit
    kept as a word."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("’", "'").replace("‘", "'")
    text = text.replace("&", " and ")
    text = re.sub(r"(?<!\w)-(\d)", r"minus \1", text)
    return (text.replace("-", " ").replace("—", " ")
            .replace("–", " "))


def _expand_token(tok: str) -> list[str]:
    if tok and (tok[0].isdigit() or tok[0] == "$"):
        return _expand_number(tok)
    if tok.endswith("'") and len(tok) > 2:
        tok = tok.rstrip("'")
    return [tok] if tok else []


def tokenize(text: str) -> list[str]:
    """split input text into normalized lookup tokens.

    normalize_text + numbers expanded to words. leading/trailing
    apostrophes kept only in known shapes ("'em"); trailing
    possessive apostrophe stripped."""
    tokens = []
    for tok in _TOKEN_RE.findall(normalize_text(text)):
        tokens += _expand_token(tok)
    return tokens


def tokenize_with_punct(text: str) -> list[tuple[str, str]]:
    """tokens with the punctuation that follows each, for timing.

    same normalization as tokenize; expanded number words carry
    punctuation on the last word only. returns [(token,
    punct_after)] with punct_after the strongest mark in the run
    ('' when none)."""
    text = normalize_text(text)
    out: list[tuple[str, str]] = []
    matches = list(_TOKEN_RE.finditer(text))
    strength = {",": 1, ";": 2, ":": 2, "…": 3, ".": 4, "!": 4, "?": 4}
    for i, m in enumerate(matches):
        words = _expand_token(m.group(0))
        if not words:
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        puncts = _PUNCT_RE.findall(text[m.end():end])
        punct = ""
        for run in puncts:
            for ch in run:
                if strength.get(ch, 0) > strength.get(punct, 0):
                    punct = ch
        for j, word in enumerate(words):
            out.append((word, punct if j == len(words) - 1 else ""))
    return out


class WordParamError(ValueError):
    """bad per-word parameter notation; message names the token."""


@dataclass
class WordParams:
    """per-word parameters from word[param=val:...] (docs/word-params.md)."""
    gap: float | None = None      # seconds after this word
    speed: float | None = None    # rate multiplier, >1 faster
    hold: float | None = None     # stretch core to this many seconds
    pitch: float | None = None    # semitone offset
    gain: float | None = None     # db
    artist: str | None = None     # pin to this artist


@dataclass
class ParsedToken:
    token: str
    punct: str = ""
    params: WordParams | None = None


_PARAM_RANGES = {"gap": (-0.5, 5.0), "speed": (0.5, 2.0),
                 "hold": (0.05, 5.0), "pitch": (-12.0, 12.0),
                 "gain": (-30.0, 30.0)}
_PARAM_NAMES = tuple(sorted([*_PARAM_RANGES, "artist"]))


def _parse_param_block(block: str, chunk: str) -> WordParams:
    if not block.strip():
        raise WordParamError(
            f"word-params: empty param block in token {chunk!r}")
    params = WordParams()
    seen: set[str] = set()
    for part in block.split(":"):
        if "=" not in part:
            raise WordParamError(
                f"word-params: expected name=value, got {part!r} "
                f"in token {chunk!r}")
        name, _, value = part.partition("=")
        name, value = name.strip(), value.strip()
        if name not in _PARAM_NAMES:
            raise WordParamError(
                f"word-params: unknown param {name!r} in token "
                f"{chunk!r} (known: {', '.join(_PARAM_NAMES)})")
        if name in seen:
            raise WordParamError(
                f"word-params: duplicate param {name!r} in token {chunk!r}")
        seen.add(name)
        if name == "artist":
            if not value:
                raise WordParamError(
                    f"word-params: artist needs a name in token {chunk!r}")
            params.artist = value.replace("_", " ")
            continue
        try:
            num = float(value)
        except ValueError:
            raise WordParamError(
                f"word-params: {name}={value!r} is not a number "
                f"in token {chunk!r}") from None
        lo, hi = _PARAM_RANGES[name]
        if not lo <= num <= hi:
            raise WordParamError(
                f"word-params: {name}={num} out of range "
                f"[{lo}, {hi}] in token {chunk!r}")
        setattr(params, name, num)
    if params.speed is not None and params.hold is not None:
        raise WordParamError(
            f"word-params: speed and hold are mutually exclusive "
            f"in token {chunk!r}")
    return params


def parse_input(text: str) -> list[ParsedToken]:
    """tokenize say input incl. word[param=val:...] blocks.

    plain text tokenizes exactly as tokenize_with_punct always has;
    a param block attaches to the last token of its chunk (hyphen
    halves split first). punctuation on either side of the block
    counts. malformed notation raises WordParamError naming the
    chunk — never silently ignored. see docs/word-params.md.
    """
    strength = {",": 1, ";": 2, ":": 2, "…": 3, ".": 4, "!": 4, "?": 4}
    out: list[ParsedToken] = []
    for chunk in (text or "").split():
        params = None
        bare = chunk
        if "[" in chunk or "]" in chunk:
            m = re.fullmatch(r"([^\[\]]*)\[([^\[\]]*)\]([^\[\]]*)", chunk)
            if not m:
                raise WordParamError(
                    f"word-params: malformed param block in token "
                    f"{chunk!r} (shape: word[param=value])")
            pre, block, post = m.groups()
            if post and not re.fullmatch(r"[,;:.!?…]+", post):
                raise WordParamError(
                    f"word-params: unexpected {post!r} after param "
                    f"block in token {chunk!r}")
            params = _parse_param_block(block, chunk)
            bare = pre + post
        tp = tokenize_with_punct(bare)
        if not tp:
            if params is not None:
                raise WordParamError(
                    f"word-params: param block with no word in "
                    f"token {chunk!r}")
            # standalone punctuation chunk: belongs to previous word
            if out:
                for ch in bare:
                    if strength.get(ch, 0) > strength.get(out[-1].punct, 0):
                        out[-1].punct = ch
            continue
        for i, (tok, punct) in enumerate(tp):
            out.append(ParsedToken(
                tok, punct,
                params if i == len(tp) - 1 else None))
    return out


def _apostrophe_key(word: str) -> str:
    return word.replace("'", "")


@dataclass
class Candidate:
    word_id: str
    lemma: str
    artist: str
    song: str
    song_id: str
    confidence: float
    duration_s: float
    rms_db: float | None = None
    syllable_count: int | None = None
    score: float = 0.0


@dataclass
class Choice:
    token: str
    candidate: Candidate | None  # None = skipped, not in corpus
    punct: str = ""  # punctuation after this token in the input
    params: WordParams | None = None  # per-word params, if notated
    # True when every instance was flagged 'wrong' and the pick is
    # the least-flagged fallback (reported, never silent)
    flagged_fallback: bool = False


_CANDIDATE_SELECT = """select w.id, lower(w.lemma) as lemma,
                  a.name as artist, s.title as song, s.id as song_id,
                  coalesce(w.confidence, 0) as confidence,
                  coalesce(w.duration_s, w.end_s - w.start_s) as duration_s,
                  w.rms_db, w.syllable_count
           from word w
           join artist a on a.id = w.artist_id
           join phrase p on p.id = w.phrase_id
           join song s on s.id = p.song_id
           where w.lemma is not null"""


def _group_candidates(rows) -> dict[str, list[Candidate]]:
    by_lemma: dict[str, list[Candidate]] = {}
    for r in rows:
        by_lemma.setdefault(r["lemma"], []).append(Candidate(
            word_id=r["id"], lemma=r["lemma"], artist=r["artist"],
            song=r["song"], song_id=r["song_id"],
            confidence=float(r["confidence"]),
            duration_s=float(r["duration_s"]),
            rms_db=r["rms_db"], syllable_count=r["syllable_count"]))
    # apostrophe-insensitive aliases: "dont" -> candidates of "don't".
    # only added when the bare form isn't itself a lemma.
    for lemma in list(by_lemma):
        bare = _apostrophe_key(lemma)
        if bare != lemma and bare not in by_lemma:
            by_lemma[bare] = by_lemma[lemma]
    return by_lemma


def load_candidates(conn: sqlite3.Connection) -> dict[str, list[Candidate]]:
    """all word instances grouped by normalized lemma, plus an
    apostrophe-insensitive alias for each lemma that has one.

    full-corpus load — cli/coverage use. the web say path must use
    load_candidates_for: at 474k words this took 6s+ and ~100mb
    per request on the 1gb box (dec 18 2026 hang)."""
    conn.row_factory = sqlite3.Row
    return _group_candidates(conn.execute(_CANDIDATE_SELECT).fetchall())


def _base_score_sql(token: str) -> str:
    """choose()'s context-free score as sql: confidence minus
    duration-sanity penalty (mirrors _duration_penalty). ranking
    in sql so the shortlist limit keeps the right instances."""
    expected = 0.10 + 0.055 * len(_apostrophe_key(token))
    dur = "coalesce(w.duration_s, w.end_s - w.start_s)"
    ratio = f"({dur} / {expected:.4f})"
    return (f"(coalesce(w.confidence, 0) - case"
            f" when {dur} <= 0 then 2.0"
            f" when {ratio} < 0.65 then 0.85 * abs(ln({ratio} / 0.65))"
            f" when {ratio} > 1.6 then 0.4 * ln({ratio} / 1.6)"
            f" else 0.0 end)")


def load_candidates_for(conn: sqlite3.Connection,
                        tokens: list[str],
                        params: list | None = None,
                        artist_bias: str | None = None,
                        wrong_ids: set | None = None,
                        seed: int = 0, shuffle: bool = False,
                        ) -> dict[str, list[Candidate]]:
    """shortlist per token, ranked+limited in sql (oz dec 18 2026:
    "if you say the, you don't need all of the the's — one the for
    each the in the thing, tops"; no object cache, cache what you
    need and work with that).

    per distinct token: top-k by base score (confidence - duration
    penalty), k occurrence-scaled, tens not thousands — enough for
    choose()'s context scoring (same-song/reuse/seed/artist-bias
    adjustments total <=0.82, so we keep everything within 0.9 of
    the best base score, floor 32, cap 128). quality-floor
    instances rank first when any exist (floor in sql, mirrors
    _clears_quality_floor); flagged-wrong rank last. artist pin
    (word param) and artist bias get their own filtered shortlists
    unioned in, so a pin never starves behind the global top-k.
    lemmas stored lowercase; bare arm catches "dont" -> "don't".

    shuffle (oz dec 18 2026): fetch a 4x quality pool and sample
    the shortlist from it, so the same top-k doesn't win every
    time. seeded by (seed, token) — reproducible when a seed is
    given; seed 0 shuffles from system randomness. quality-floor
    instances are sampled first; non-floor only fill gaps."""
    import random as _random
    from collections import Counter
    counts = Counter(t for t in tokens if t)
    if not counts:
        return {}
    conn.row_factory = sqlite3.Row
    by_lemma: dict[str, list[Candidate]] = {}
    wrong_ids = wrong_ids or set()
    for token, occ in counts.items():
        k = min(128, max(32, occ * 16))
        pins = {p.artist for i, p in enumerate(params or [])
                if p is not None and p.artist
                and i < len(tokens) and tokens[i] == token}
        pool = min(256, k * 4) if shuffle else k
        queries: list[tuple[str | None, int]] = [(None, pool)]
        queries += [(pin, pool) for pin in sorted(pins)]
        if artist_bias:
            queries.append((artist_bias, pool))
        seen: dict[str, Candidate] = {}
        for artist, limit in queries:
            expected = 0.10 + 0.055 * len(_apostrophe_key(token))
            dur = "coalesce(w.duration_s, w.end_s - w.start_s)"
            floor = (f"(coalesce(w.confidence, 0) >= 0.45"
                     f" and {dur} >= {max(0.10, 0.40 * expected):.4f}"
                     f" and {dur} <= {max(1.2, 4.0 * expected):.4f})")
            sql = (_CANDIDATE_SELECT
                   + " and (w.lemma = ?"
                   + " or replace(w.lemma, '''', '') = ?)")
            args: list = [token, _apostrophe_key(token)]
            if artist:
                sql += " and lower(a.name) = lower(?)"
                args.append(artist)
            wrong_case = ""
            if wrong_ids:
                marks = ",".join("?" * len(wrong_ids))
                wrong_case = f"(w.id in ({marks})) asc, "
                args += sorted(wrong_ids)
            sql += (f" order by {wrong_case}{floor} desc,"
                    f" {_base_score_sql(token)} desc, w.id asc"
                    f" limit ?")
            args.append(limit)
            for r in conn.execute(sql, args).fetchall():
                cand = Candidate(
                    word_id=r["id"], lemma=r["lemma"],
                    artist=r["artist"], song=r["song"],
                    song_id=r["song_id"],
                    confidence=float(r["confidence"]),
                    duration_s=float(r["duration_s"]),
                    rms_db=r["rms_db"],
                    syllable_count=r["syllable_count"])
                seen.setdefault(cand.word_id, cand)
        if seen:
            cands = list(seen.values())
            # trim to choose()'s reachable band, floor 32
            scored = sorted(
                cands,
                key=lambda c: -(c.confidence
                                - _duration_penalty(token,
                                                    c.duration_s)))
            best = (scored[0].confidence
                    - _duration_penalty(token, scored[0].duration_s))
            keep = [c for c in scored
                    if c.confidence - _duration_penalty(
                        token, c.duration_s) >= best - 0.9]
            shortlist = keep if len(keep) >= 32 else scored[:32]
            if shuffle and len(shortlist) > k:
                rng = (_random.Random(f"shuffle:{seed}:{token}")
                       if seed else _random.Random())
                floored = [c for c in shortlist
                           if _clears_quality_floor(token, c)]
                rest = [c for c in shortlist if c not in floored]
                if len(floored) >= k:
                    shortlist = rng.sample(floored, k)
                else:
                    shortlist = floored + rng.sample(
                        rest, min(k - len(floored), len(rest)))
            by_lemma[token] = shortlist
    return by_lemma


def _expected_duration(word: str) -> float:
    """plausible spoken core ~0.10s + 0.055s/letter (rap runs fast)."""
    return 0.10 + 0.055 * len(_apostrophe_key(word))


def _duration_penalty(word: str, duration_s: float) -> float:
    """0 for a plausible spoken duration, growing as it gets absurd.

    log-ratio based so a 5.7s "the" is buried (~1.2) while a held
    "yeaaah" at 2x expected only loses ~0.28. asymmetric (oz dec 13
    2026, truncated "bitch" report): too SHORT is the dangerous side —
    a core far under expected is usually whisper ending the word
    before its final consonant, so it sounds cut off ("BI"); too
    long is mostly dead air. short side penalized ~2x harder, but
    only outside a dead zone [0.65x, 1.6x] expected: inside it,
    duration says nothing about quality and must not reshuffle
    otherwise-good instances (first version of this penalty promoted
    a mislabeled 0.38s instance over clear 0.30s ones).
    """
    expected = _expected_duration(word)
    if duration_s <= 0:
        return 2.0
    ratio = duration_s / expected
    if ratio < 0.65:
        return 0.85 * abs(math.log(ratio / 0.65))
    if ratio > 1.6:
        return 0.4 * math.log(ratio / 1.6)
    return 0.0


# quality floor (oz dec 13 2026): when at least one instance clears
# it, instances below it are not candidates at all — variety/reuse
# penalties and artist bias must not be able to drag selection down
# into short/low-confidence slices that truncate or mislabel. when
# NOTHING clears it, the full pool stays (coverage never collapses:
# a bad instance still beats a silent skip, per the ransom aesthetic).
QUALITY_MIN_CONFIDENCE = 0.45
QUALITY_MIN_DURATION_FRAC = 0.40   # of expected duration
QUALITY_MIN_DURATION_S = 0.10
QUALITY_MAX_DURATION_FRAC = 4.0
QUALITY_MAX_DURATION_S = 1.2


def _clears_quality_floor(word: str, c: Candidate) -> bool:
    expected = _expected_duration(word)
    return (c.confidence >= QUALITY_MIN_CONFIDENCE
            and c.duration_s >= max(QUALITY_MIN_DURATION_S,
                                    QUALITY_MIN_DURATION_FRAC * expected)
            and c.duration_s <= max(QUALITY_MAX_DURATION_S,
                                    QUALITY_MAX_DURATION_FRAC * expected))


def choose(tokens: list[str], by_lemma: dict[str, list[Candidate]],
           seed: int = 0, artist_bias: str | None = None,
           puncts: list[str] | None = None,
           params: list[WordParams | None] | None = None,
           flags: dict | None = None) -> list[Choice]:
    """pick one instance per token; missing words come back as skips.

    a per-word artist param pins that token: only that artist's
    instances are candidates, and if they have none the word skips
    (no silent fallback to another voice).

    flags (word_id -> flags.WordFlag, oz dec 13 2026): 'wrong'
    instances are hard-excluded while any unflagged instance exists
    (artist pin included — a pin to an artist whose only instance
    is flagged wrong falls back within the pin, marked
    flagged_fallback, rather than skipping or escaping the pin)."""
    rng = random.Random(seed)
    choices: list[Choice] = []
    prev: Candidate | None = None
    used: set[str] = set()
    for ti, tok in enumerate(tokens):
        punct = puncts[ti] if puncts and ti < len(puncts) else ""
        wp = params[ti] if params and ti < len(params) else None
        cands = by_lemma.get(tok) or by_lemma.get(_apostrophe_key(tok))
        if cands and wp is not None and wp.artist:
            cands = [c for c in cands
                     if c.artist.lower() == wp.artist.lower()]
        if not cands:
            choices.append(Choice(tok, None, punct, wp))
            continue
        flags = flags or {}
        unflagged = [c for c in cands
                     if not (flags.get(c.word_id)
                             and flags[c.word_id].wrong)]
        all_wrong = not unflagged
        if unflagged:
            cands = unflagged
        floored = [c for c in cands if _clears_quality_floor(tok, c)]
        if floored:
            cands = floored
        best: Candidate | None = None
        for c in cands:
            score = c.confidence - _duration_penalty(tok, c.duration_s)
            flag = flags.get(c.word_id)
            if flag is not None:
                score += flag.score_adjustment()
                if all_wrong:
                    from .flags import WRONG_FALLBACK_PENALTY
                    score -= WRONG_FALLBACK_PENALTY * flag.wrong_count
            if prev is not None:
                if c.song_id == prev.song_id:
                    score -= 0.25
                elif c.artist == prev.artist:
                    score -= 0.08
            if c.word_id in used:
                score -= 0.15
            if artist_bias and c.artist.lower() == artist_bias.lower():
                score += 0.30
            if seed != 0:
                score += rng.uniform(0, 0.12)
            scored = Candidate(**{**c.__dict__, "score": score})
            if (best is None or scored.score > best.score
                    or (scored.score == best.score
                        and scored.word_id < best.word_id)):
                best = scored
        choices.append(Choice(tok, best, punct, wp,
                              flagged_fallback=all_wrong))
        used.add(best.word_id)
        prev = best
    return choices


def build_edl(text: str, choices: list[Choice], gap_s: float = 0.0,
              engine: str = "rubberband", pitch: float = 0.0,
              pitch_vary: float = 0.0, seed: int = 0,
              boundary_extend: bool = True,
              timing: str = "model", speechiness: float = 1.0) -> Edl:
    """programmatic edl: free anchor, sequential, tight by default.

    timing="model" (default, oz dec 12 2026): per-join gap predicted
    by ransom_note.timing so splices land like rapid voice-changing
    speech; gap_s then acts as an added constant offset.
    timing="constant": every join exactly gap_s (0 default — oz
    heard 0.12s constant gaps as "very spaced out").
    pitch_vary adds a deterministic per-word semitone wobble.
    """
    from .timing import WordSide, predict_gap
    rng = random.Random(f"pitch:{seed}:{text}")
    trng = random.Random(f"timing:{seed}:{text}")
    said = [ch for ch in choices if ch.candidate is not None]
    events = []
    for i, ch in enumerate(said):
        wobble = rng.uniform(-pitch_vary, pitch_vary) if pitch_vary else 0.0
        prev_gap = (said[i - 1].params.gap if i > 0
                    and said[i - 1].params is not None else None)
        if prev_gap is not None:
            # explicit per-word gap after the previous word beats
            # timing model, punctuation pause, and --gap offset
            gap = prev_gap
        elif timing == "model" and i > 0:
            prev = said[i - 1]
            gap = gap_s + predict_gap(
                WordSide(prev.token, prev.candidate.duration_s,
                         prev.candidate.confidence, prev.candidate.rms_db,
                         prev.candidate.syllable_count,
                         prev.candidate.artist),
                WordSide(ch.token, ch.candidate.duration_s,
                         ch.candidate.confidence, ch.candidate.rms_db,
                         ch.candidate.syllable_count,
                         ch.candidate.artist),
                punct=prev.punct,
                position_frac=i / max(1, len(said) - 1),
                speechiness=speechiness, rng=trng)
        else:
            gap = gap_s
        wp = ch.params
        events.append(Event(
            source_kind="word", source_id=ch.candidate.word_id,
            gap_s=round(gap, 4), anchor="free",
            pitch_semitones=round(
                pitch + wobble + (wp.pitch if wp and wp.pitch else 0.0), 3),
            stretch_ratio=(round(1.0 / wp.speed, 4)
                           if wp and wp.speed else 1.0),
            stretch_to_s=wp.hold if wp else None,
            gain_db=wp.gain if wp and wp.gain else 0.0,
            note=f"say: {ch.token}"))
    return Edl(title=f"say: {text}", events=events,
               distribution_intent="private", engine=engine,
               loudness_match=False, boundary_extend=boundary_extend)


def report(choices: list[Choice]) -> str:
    """terminal report: chosen instances, skips, sentence coverage."""
    lines = []
    for ch in choices:
        if ch.candidate is None:
            lines.append(f"  {ch.token:<16} — skipped (not in corpus)")
        else:
            c = ch.candidate
            lines.append(f"  {ch.token:<16} {c.artist} — {c.song} "
                         f"(conf {c.confidence:.2f}, {c.duration_s:.2f}s)"
                         + (" [all instances flagged wrong — "
                            "least-flagged fallback]"
                            if ch.flagged_fallback else ""))
    said = sum(1 for ch in choices if ch.candidate)
    total = len(choices)
    pct = 100.0 * said / total if total else 0.0
    skipped = [ch.token for ch in choices if ch.candidate is None]
    lines.append(f"coverage: {said}/{total} words ({pct:.0f}%)"
                 + (f"; skipped: {', '.join(skipped)}" if skipped else ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ransom_note.say",
        description="say a sentence in corpus voices; unknown words are "
                    "silently skipped in audio, listed in the report")
    ap.add_argument("text", nargs="+", help="the sentence to say")
    ap.add_argument("--gap", type=float, default=0.0,
                    help="constant gap seconds; with --timing model "
                         "(default) it is an offset added to the "
                         "predicted per-join gap")
    ap.add_argument("--timing", choices=("model", "constant"),
                    default="model",
                    help="model: predicted speech-like gaps (default); "
                         "constant: every join exactly --gap")
    ap.add_argument("--speechiness", type=float, default=1.0,
                    help="scale predicted gaps/pauses (1 = speech, "
                         "0 = tight sung joins)")
    ap.add_argument("--engine", choices=ENGINES, default="rubberband")
    ap.add_argument("--pitch", type=float, default=0.0,
                    help="global pitch shift, semitones")
    ap.add_argument("--pitch-vary", type=float, default=0.0,
                    help="per-word pitch wobble, +/- semitones")
    ap.add_argument("--seed", type=int, default=0,
                    help="instance-choice variety (0 = always best)")
    ap.add_argument("--artist", default=None,
                    help="bias instance choice toward this artist")
    ap.add_argument("--out", type=Path, default=None,
                    help="output wav (default renders/<edl-hash>.wav)")
    ap.add_argument("--no-boundary-extend", action="store_true",
                    help="old hard cuts at whisper boundaries (default: "
                         "extend word tails until they decay, crossfade "
                         "joins — oz dec 12 2026)")
    ap.add_argument("--dry-run", action="store_true",
                    help="show chosen instances + skips, render nothing")
    ap.add_argument("--db", type=Path, default=ROOT / "ransom.db")
    ap.add_argument("--blobs", type=Path, default=ROOT / "blobs")
    args = ap.parse_args(argv)

    text = " ".join(args.text)
    try:
        parsed = parse_input(text)
    except WordParamError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    tokens = [p.token for p in parsed]
    if not tokens:
        print("nothing to say: no words in input", file=sys.stderr)
        return 2
    conn = dbmod.connect(args.db)
    dbmod.ensure_say_indexes(conn)
    from .flags import flags_path_for, load_flags
    choices = choose(tokens, load_candidates_for(conn, tokens),
                     seed=args.seed,
                     artist_bias=args.artist,
                     puncts=[p.punct for p in parsed],
                     params=[p.params for p in parsed],
                     flags=load_flags(flags_path_for(args.db)))
    print(report(choices))
    if not any(ch.candidate for ch in choices):
        print("corpus can't say any of that — nothing rendered")
        return 1
    if args.dry_run:
        return 0

    from . import dsp
    from .render import render, store_edl
    edl = build_edl(text, choices, gap_s=args.gap, engine=args.engine,
                    pitch=args.pitch, pitch_vary=args.pitch_vary,
                    seed=args.seed,
                    boundary_extend=not args.no_boundary_extend,
                    timing=args.timing, speechiness=args.speechiness)
    edl = resolve(conn, edl)
    out = args.out or (ROOT / "renders" / f"{edl.hash()}.wav")
    report_path = out.with_suffix(".report.json")
    if out.exists() and report_path.exists():
        print(f"cached render: {out}")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    mix, render_report = render(edl, args.blobs)
    dsp.write_wav(out, mix, edl.sample_rate)
    render_report["say"] = {
        "text": text,
        "skipped": [ch.token for ch in choices if ch.candidate is None],
        "coverage": (sum(1 for ch in choices if ch.candidate)
                     / len(choices)),
    }
    render_report["edl_id"] = store_edl(conn, edl)
    report_path.write_text(json.dumps(render_report, indent=2))
    print(f"rendered {render_report['duration_s']}s -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
