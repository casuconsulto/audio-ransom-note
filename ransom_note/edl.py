"""edit decision list (edl) format: hand-writable, validated, resolvable.

format choice: yaml primary, json accepted with the identical schema.
yaml because an edl is hand-written and hand-edited — comments carry the
*why* of a splice ("thesis exchange, do not move"), which json cannot.
json is accepted because the matcher (spec §7) will generate edls
programmatically and should not need a yaml emitter. both parse to the
same dict, validated by the same code.

an event references its source one of four ways:
  phrase_id:      exact phrase row
  word_id:        exact word row
  phrase_query:   {text_contains, artist?, min_confidence?} -> best match
  word_query:     {lemma, artist?, position?, min_confidence?} -> best match
queries resolve against ransom.db at load; the resolved ids are what get
stored and hashed, so a render is reproducible even if a later ingest
adds a better-matching phrase.

placement: `at_s` (seconds into the render) or sequential mode — events
with no `at_s` are placed after the previous event plus `gap_s`
(ransom mode's natural shape). anchor modes per spec §8.3: `free`
(place as written), `onset` (align core start to at_s — the default
meaning of at_s), `beat` (quantize at_s to the edl grid: grid_bpm +
grid_offset_s). stretch: `stretch_ratio` (>1 = longer) xor
`stretch_to_s` (target core duration). pitch: `pitch_semitones`.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ENGINES = ("rubberband", "ffmpeg", "phasevocoder")
ANCHORS = ("beat", "onset", "free")
INTENTS = ("private", "share_private", "publish")
# spec §11: publish may only draw from these rights classes
PUBLISHABLE = ("own", "licensed", "public_domain")


class EdlError(ValueError):
    """validation or resolution failure, with a message a human can act on."""


@dataclass
class Event:
    source_kind: str  # 'phrase' | 'word'
    source_id: str
    at_s: float | None = None
    gap_s: float = 0.08
    anchor: str = "onset"
    pitch_semitones: float = 0.0
    stretch_ratio: float = 1.0
    stretch_to_s: float | None = None
    gain_db: float = 0.0
    engine: str | None = None  # None -> edl default
    crossfade_pre_ms: float = 15.0
    crossfade_post_ms: float = 25.0
    duck_db: float | None = None  # None -> edl default
    verdict: str = "pending"
    note: str | None = None
    # filled at resolution:
    row: dict = field(default_factory=dict)


@dataclass
class Edl:
    title: str
    events: list[Event]
    distribution_intent: str = "private"
    host: dict | None = None  # {external_id|song_id, stem, start_s, duration_s}
    engine: str = "rubberband"
    grid_bpm: float | None = None
    grid_offset_s: float = 0.0
    duck_db: float = 3.0
    loudness_match: bool = True
    # say-mode boundary fix (oz dec 12 2026): extend word slices into
    # their handles until the tail decays, crossfade the joins.
    # opt-in per edl; say builds with it on, hand edls default off so
    # existing renders/hashes are untouched.
    boundary_extend: bool = False
    intruder_offset_db: float = -1.5  # spec §8.5: slightly under host
    master_target_rms_db: float = -14.0
    true_peak_ceiling_db: float = -1.0
    sample_rate: int = 44100
    raw: dict = field(default_factory=dict)

    def canonical(self) -> dict:
        """resolved, hashable form: ids not queries, defaults explicit."""
        return {
            "title": self.title, "intent": self.distribution_intent,
            "host": self.host, "engine": self.engine,
            "grid_bpm": self.grid_bpm, "grid_offset_s": self.grid_offset_s,
            "duck_db": self.duck_db, "loudness_match": self.loudness_match,
            "boundary_extend": self.boundary_extend,
            "intruder_offset_db": self.intruder_offset_db,
            "master_target_rms_db": self.master_target_rms_db,
            "true_peak_ceiling_db": self.true_peak_ceiling_db,
            "sample_rate": self.sample_rate,
            "events": [{
                "kind": e.source_kind, "id": e.source_id, "at_s": e.at_s,
                "gap_s": e.gap_s, "anchor": e.anchor,
                "pitch": e.pitch_semitones, "stretch": e.stretch_ratio,
                "stretch_to_s": e.stretch_to_s, "gain_db": e.gain_db,
                "engine": e.engine, "xf_pre": e.crossfade_pre_ms,
                "xf_post": e.crossfade_post_ms, "duck_db": e.duck_db,
                "verdict": e.verdict,
            } for e in self.events],
        }

    def hash(self) -> str:
        blob = json.dumps(self.canonical(), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:16]


def _num(d: dict, key: str, default, lo=None, hi=None, ctx="edl"):
    v = d.get(key, default)
    if v is None:
        return None
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise EdlError(f"{ctx}: {key} must be a number, got {v!r}")
    if lo is not None and v < lo:
        raise EdlError(f"{ctx}: {key}={v} below minimum {lo}")
    if hi is not None and v > hi:
        raise EdlError(f"{ctx}: {key}={v} above maximum {hi}")
    return float(v)


def parse_edl(data: dict) -> Edl:
    """validate a parsed yaml/json dict into an Edl (unresolved sources)."""
    if not isinstance(data, dict):
        raise EdlError("edl root must be a mapping")
    unknown = set(data) - {"title", "distribution_intent", "host", "engine",
                           "grid_bpm", "grid_offset_s", "duck_db",
                           "loudness_match", "boundary_extend", "intruder_offset_db",
                           "master_target_rms_db", "true_peak_ceiling_db",
                           "sample_rate", "events"}
    if unknown:
        raise EdlError(f"edl: unknown keys {sorted(unknown)}")
    intent = data.get("distribution_intent", "private")
    if intent not in INTENTS:
        raise EdlError(f"distribution_intent must be one of {INTENTS}, got {intent!r}")
    engine = data.get("engine", "rubberband")
    if engine not in ENGINES:
        raise EdlError(f"engine must be one of {ENGINES}, got {engine!r}")
    host = data.get("host")
    if host is not None:
        if not isinstance(host, dict) or not (host.get("external_id") or host.get("song_id")):
            raise EdlError("host needs external_id or song_id")
        if host.get("stem", "instrumental") not in ("instrumental", "mix", "vocal"):
            raise EdlError("host.stem must be instrumental|mix|vocal")
        _num(host, "start_s", 0, lo=0, ctx="host")
        _num(host, "duration_s", None, lo=0.1, ctx="host")
    raw_events = data.get("events")
    if not raw_events or not isinstance(raw_events, list):
        raise EdlError("edl needs a non-empty events list")
    events = []
    for i, ev in enumerate(raw_events):
        ctx = f"events[{i}]"
        if not isinstance(ev, dict):
            raise EdlError(f"{ctx}: must be a mapping")
        refs = [k for k in ("phrase_id", "word_id", "phrase_query", "word_query") if k in ev]
        if len(refs) != 1:
            raise EdlError(f"{ctx}: exactly one of phrase_id/word_id/phrase_query/word_query, got {refs}")
        ref = refs[0]
        kind = "phrase" if ref.startswith("phrase") else "word"
        anchor = ev.get("anchor", "onset")
        if anchor not in ANCHORS:
            raise EdlError(f"{ctx}: anchor must be one of {ANCHORS}")
        eng = ev.get("engine")
        if eng is not None and eng not in ENGINES:
            raise EdlError(f"{ctx}: engine must be one of {ENGINES}")
        if "stretch_ratio" in ev and "stretch_to_s" in ev:
            raise EdlError(f"{ctx}: stretch_ratio xor stretch_to_s, not both")
        e = Event(
            source_kind=kind,
            source_id=str(ev[ref]) if ref.endswith("_id") else "",
            at_s=_num(ev, "at_s", None, lo=0, ctx=ctx),
            gap_s=_num(ev, "gap_s", 0.08, lo=0, hi=5, ctx=ctx),
            anchor=anchor,
            pitch_semitones=_num(ev, "pitch_semitones", 0, lo=-12, hi=12, ctx=ctx),
            stretch_ratio=_num(ev, "stretch_ratio", 1.0, lo=0.25, hi=4.0, ctx=ctx),
            stretch_to_s=_num(ev, "stretch_to_s", None, lo=0.05, ctx=ctx),
            gain_db=_num(ev, "gain_db", 0, lo=-30, hi=30, ctx=ctx),
            engine=eng,
            crossfade_pre_ms=_num(ev, "crossfade_pre_ms", 15, lo=0, hi=200, ctx=ctx),
            crossfade_post_ms=_num(ev, "crossfade_post_ms", 25, lo=0, hi=200, ctx=ctx),
            duck_db=_num(ev, "duck_db", None, lo=0, hi=24, ctx=ctx),
            verdict=ev.get("verdict", "pending"),
            note=ev.get("note"),
        )
        e.row = {"_query": ev[ref]} if ref.endswith("_query") else {}
        events.append(e)
    edl = Edl(
        title=str(data.get("title", "untitled")), events=events,
        distribution_intent=intent, host=host, engine=engine,
        grid_bpm=_num(data, "grid_bpm", None, lo=20, hi=300),
        grid_offset_s=_num(data, "grid_offset_s", 0, lo=0),
        duck_db=_num(data, "duck_db", 3.0, lo=0, hi=24),
        loudness_match=bool(data.get("loudness_match", True)),
        boundary_extend=bool(data.get("boundary_extend", False)),
        intruder_offset_db=_num(data, "intruder_offset_db", -1.5, lo=-24, hi=12),
        master_target_rms_db=_num(data, "master_target_rms_db", -14.0, lo=-40, hi=0),
        true_peak_ceiling_db=_num(data, "true_peak_ceiling_db", -1.0, lo=-12, hi=0),
        sample_rate=int(data.get("sample_rate", 44100)),
        raw=data,
    )
    if any(e.anchor == "beat" for e in events) and not edl.grid_bpm:
        raise EdlError("anchor=beat needs grid_bpm in the edl")
    return edl


def load_edl(path: Path) -> Edl:
    text = Path(path).read_text()
    data = json.loads(text) if Path(path).suffix == ".json" else yaml.safe_load(text)
    return parse_edl(data)


def _resolve_query(conn: sqlite3.Connection, e: Event, ctx: str) -> str:
    q = e.row["_query"]
    if not isinstance(q, dict):
        raise EdlError(f"{ctx}: query must be a mapping")
    min_conf = float(q.get("min_confidence", 0.0))
    if e.source_kind == "phrase":
        needle = q.get("text_contains")
        if not needle:
            raise EdlError(f"{ctx}: phrase_query needs text_contains")
        sql = """select p.id from phrase p join artist a on a.id=p.artist_id
                 where lower(p.text) like ? and coalesce(p.confidence,0)>=?"""
        args: list = [f"%{str(needle).lower()}%", min_conf]
    else:
        lemma = q.get("lemma") or q.get("text")
        if not lemma:
            raise EdlError(f"{ctx}: word_query needs lemma")
        sql = """select w.id from word w join artist a on a.id=w.artist_id
                 where lower(w.lemma)=? and coalesce(w.confidence,0)>=?"""
        args = [str(lemma).lower(), min_conf]
        if q.get("position"):
            sql += " and w.position_in_phrase=?"
            args.append(q["position"])
    if q.get("artist"):
        sql += " and lower(a.name)=?"
        args.append(str(q["artist"]).lower())
    table = "phrase" if e.source_kind == "phrase" else "word"
    sql += f" order by coalesce({table[0]}.confidence,0) desc limit 1"
    row = conn.execute(sql, args).fetchone()
    if not row:
        raise EdlError(f"{ctx}: no {e.source_kind} matches query {q!r}")
    return row[0]


def resolve(conn: sqlite3.Connection, edl: Edl) -> Edl:
    """fill source ids + row data (stem blob, ranges, rights) from the db."""
    conn.row_factory = sqlite3.Row
    for i, e in enumerate(edl.events):
        ctx = f"events[{i}]"
        if not e.source_id:
            e.source_id = _resolve_query(conn, e, ctx)
        if e.source_kind == "phrase":
            row = conn.execute(
                """select p.*, st.blob_sha256, st.kind as stem_kind, b.ext,
                          a.name as artist_name, s.title as song_title,
                          s.rights_class, s.external_id
                   from phrase p join stem st on st.id=p.stem_id
                   join blob b on b.sha256=st.blob_sha256
                   join artist a on a.id=p.artist_id join song s on s.id=p.song_id
                   where p.id=?""", (e.source_id,)).fetchone()
        else:
            row = conn.execute(
                """select w.*, st.blob_sha256, st.kind as stem_kind, b.ext,
                          a.name as artist_name, s.title as song_title,
                          s.rights_class, s.external_id
                   from word w join stem st on st.id=w.stem_id
                   join blob b on b.sha256=st.blob_sha256
                   join phrase p on p.id=w.phrase_id
                   join artist a on a.id=w.artist_id join song s on s.id=p.song_id
                   where w.id=?""", (e.source_id,)).fetchone()
        if row is None:
            raise EdlError(f"{ctx}: {e.source_kind}_id {e.source_id} not in db")
        e.row = dict(row)
        if e.source_kind == "word":
            # neighbor cores in the same phrase bound boundary
            # extension: a tail may decay into the gap, never into
            # the next word (or back into the previous one).
            nxt = conn.execute(
                "select min(start_s) from word where phrase_id=? and start_s>?",
                (e.row["phrase_id"], e.row["start_s"])).fetchone()
            prv = conn.execute(
                "select max(end_s) from word where phrase_id=? and end_s<=?",
                (e.row["phrase_id"], e.row["start_s"])).fetchone()
            e.row["next_start_s"] = nxt[0] if nxt else None
            e.row["prev_end_s"] = prv[0] if prv else None
    if edl.host:
        h = edl.host
        song = conn.execute(
            "select * from song where external_id=? or id=?",
            (h.get("external_id"), h.get("song_id"))).fetchone()
        if song is None:
            raise EdlError(f"host song not in db: {h}")
        stem = conn.execute(
            """select st.*, b.ext from stem st join blob b on b.sha256=st.blob_sha256
               where st.song_id=? and st.kind=?""",
            (song["id"], h.get("stem", "instrumental"))).fetchone()
        if stem is None:
            raise EdlError(f"host song has no {h.get('stem')} stem")
        artist = conn.execute("select name from artist where id=?",
                              (song["artist_id"],)).fetchone()
        h.update(song_id=song["id"], external_id=song["external_id"],
                 title=song["title"], artist_name=artist[0],
                 rights_class=song["rights_class"],
                 blob_sha256=stem["blob_sha256"], ext=stem["ext"],
                 stem_duration_s=stem["duration_s"])
    return edl


def rights_check(edl: Edl) -> list[str]:
    """spec §11: publish intent hard-refuses private_only material.

    returns warnings for share_private; raises EdlError for publish
    conflicts. private intent always renders (design center)."""
    sources = [(e.row.get("artist_name"), e.row.get("song_title"),
                e.row.get("rights_class")) for e in edl.events]
    if edl.host:
        sources.append((edl.host.get("artist_name"), edl.host.get("title"),
                        edl.host.get("rights_class")))
    bad = sorted({f"{a} — {t} ({r})" for a, t, r in sources
                  if r not in PUBLISHABLE})
    if not bad:
        return []
    if edl.distribution_intent == "publish":
        raise EdlError(
            "distribution_intent=publish but edl draws from non-publishable "
            f"material: {bad}. spec §11: publish may only use "
            f"{PUBLISHABLE}. change intent to private or swap sources.")
    if edl.distribution_intent == "share_private":
        return [f"share_private render contains private_only material: {bad} "
                "— sharing is oz's call, made outside the tool (spec §11)"]
    return []
