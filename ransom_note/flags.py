"""word-instance feedback flags (oz dec 13, 2026).

oz taps "flag" on a word row in the render report when the sample
doesn't say that word ("the tommy wright sample still keeps coming
up and it definitely doesn't say bitch"). a 'wrong' flag excludes
that instance from ranking for that word; 'cut_off' demotes it;
'great' boosts it. verdicts are append-only rows (spec §9: a
changed mind is a new row) — the latest verdict per word instance
is the effective one, counts are kept for the all-flagged fallback.

storage is deliberately NOT ransom.db: corpus sync is vm -> box and
atomically replaces the box's ransom.db (tools/sync-corpus.sh), so
flags written on the box into ransom.db would be clobbered by the
next ingest sync. flags live in flags.db beside the (resolved)
ransom.db instead:

- sync-corpus.sh never touches flags.db (it syncs blobs/ +
  ransom.db only), and driver deploy sync sets are web/ +
  ransom_note/ only, so neither path can overwrite it;
- on the box, preview's ransom.db is a symlink into the prod root,
  so resolving the db path makes prod + preview share one flags.db;
- sync-corpus.sh pulls the box flags.db back and merges it into the
  vm copy (union by row id) before pushing the corpus, so the cli
  sees web flags and the vm copy is a backup. the box copy stays
  canonical for the web service; nothing pushes vm flags to the box.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path

from .db import now_iso

VERDICTS = ("wrong", "cut_off", "great")

# ranking effects (say.choose): 'wrong' is a hard exclusion while
# any unflagged instance exists; these are the soft weights.
CUT_OFF_PENALTY = 0.35
GREAT_BONUS = 0.15
WRONG_FALLBACK_PENALTY = 0.25  # per wrong flag, all-flagged pool only

SCHEMA = """
create table if not exists verdict (
  id text primary key,
  word_id text not null,
  verdict text not null check (verdict in ('wrong','cut_off','great')),
  note text,
  created_at text not null,
  source text);
create index if not exists idx_verdict_word on verdict(word_id, created_at);
"""


@dataclass
class WordFlag:
    """effective feedback for one word instance."""
    verdict: str | None = None   # latest verdict, None = unflagged
    wrong_count: int = 0
    cut_off_count: int = 0
    great_count: int = 0

    @property
    def wrong(self) -> bool:
        return self.verdict == "wrong"

    def score_adjustment(self) -> float:
        if self.verdict == "cut_off":
            return -CUT_OFF_PENALTY
        if self.verdict == "great":
            return GREAT_BONUS
        return 0.0


def flags_path_for(db_path: Path) -> Path:
    """flags.db beside the resolved corpus db (see module docstring).

    RANSOM_FLAGS_DB overrides, for tests and odd layouts."""
    override = os.environ.get("RANSOM_FLAGS_DB")
    if override:
        return Path(override)
    return Path(db_path).resolve().parent / "flags.db"


def connect(flags_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(flags_path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=wal")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def record_flag(flags_path: Path, word_id: str, verdict: str,
                source: str = "web", note: str | None = None) -> dict:
    """append one verdict row; returns the stored row as a dict."""
    if verdict not in VERDICTS:
        raise ValueError(
            f"unknown verdict {verdict!r} (known: {', '.join(VERDICTS)})")
    if not word_id or not isinstance(word_id, str):
        raise ValueError("word_id required")
    row = {"id": uuid.uuid4().hex, "word_id": word_id,
           "verdict": verdict, "note": note,
           "created_at": now_iso(), "source": source}
    conn = connect(flags_path)
    try:
        conn.execute(
            "insert into verdict (id, word_id, verdict, note,"
            " created_at, source) values (:id, :word_id, :verdict,"
            " :note, :created_at, :source)", row)
        conn.commit()
    finally:
        conn.close()
    return row


def load_flags(flags_path: Path) -> dict[str, WordFlag]:
    """effective flag per word_id; {} when no flags file exists yet."""
    if not Path(flags_path).exists():
        return {}
    conn = connect(flags_path)
    try:
        rows = conn.execute(
            "select word_id, verdict from verdict"
            " order by created_at, rowid").fetchall()
    finally:
        conn.close()
    flags: dict[str, WordFlag] = {}
    for r in rows:  # oldest first, so latest verdict wins
        f = flags.setdefault(r["word_id"], WordFlag())
        f.verdict = r["verdict"]
        if r["verdict"] == "wrong":
            f.wrong_count += 1
        elif r["verdict"] == "cut_off":
            f.cut_off_count += 1
        elif r["verdict"] == "great":
            f.great_count += 1
    return flags


def merge_flags(src_path: Path, dst_path: Path) -> int:
    """union src verdict rows into dst by id; returns rows added.

    used by sync-corpus.sh to pull box flags back to the vm without
    ever overwriting either side."""
    if not Path(src_path).exists():
        return 0
    src = connect(src_path)
    try:
        rows = [dict(r) for r in src.execute("select * from verdict")]
    finally:
        src.close()
    dst = connect(dst_path)
    try:
        before = dst.execute("select count(*) from verdict").fetchone()[0]
        dst.executemany(
            "insert or ignore into verdict (id, word_id, verdict,"
            " note, created_at, source) values (:id, :word_id,"
            " :verdict, :note, :created_at, :source)", rows)
        dst.commit()
        after = dst.execute("select count(*) from verdict").fetchone()[0]
    finally:
        dst.close()
    return after - before
