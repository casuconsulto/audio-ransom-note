"""phrase segmentation from word timings (spec §5 stage 4).

no lyric sheet for corpus v1, so segmentation is breath/gap based: a phrase
is one singable thought. split on a long gap, a whisper segment boundary, or
when a phrase gets too long to be one line. handles follow spec §4.3:
generous for phrases, tight for words.
"""
import re

GAP_SPLIT_S = 0.55
MAX_PHRASE_S = 12.0
MAX_PHRASE_WORDS = 16
PHRASE_HANDLE_S = 0.30
WORD_HANDLE_S = 0.08


def syllable_estimate(word: str) -> int:
    """vowel-group heuristic; good enough for budgets, not for poetry."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    groups = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and groups > 1:
        groups -= 1
    return max(1, groups)


def segment_phrases(words: list[dict]) -> list[list[dict]]:
    """words: [{text,start,end,prob?,segment?}] sorted by start.
    returns list of phrases, each a list of word dicts."""
    phrases: list[list[dict]] = []
    current: list[dict] = []
    for w in words:
        if current:
            prev = current[-1]
            gap = w["start"] - prev["end"]
            seg_break = w.get("segment") is not None and \
                prev.get("segment") is not None and w["segment"] != prev["segment"]
            too_long = (w["end"] - current[0]["start"] > MAX_PHRASE_S
                        or len(current) >= MAX_PHRASE_WORDS)
            if gap > GAP_SPLIT_S or (seg_break and gap > 0.25) or too_long:
                phrases.append(current)
                current = []
        current.append(w)
    if current:
        phrases.append(current)
    return phrases


def handles(start: float, end: float, prev_end: float | None,
            next_start: float | None, cap: float,
            duration_s: float | None) -> tuple[float, float]:
    """handle sizes that don't cross neighbor cores or file bounds."""
    pre = cap if prev_end is None else min(cap, max(0.0, (start - prev_end) / 2))
    post = cap if next_start is None else min(cap, max(0.0, (next_start - end) / 2))
    pre = min(pre, start)
    if duration_s is not None:
        post = min(post, max(0.0, duration_s - end))
    return round(pre, 3), round(post, 3)
