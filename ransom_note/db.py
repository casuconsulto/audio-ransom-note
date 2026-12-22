"""sqlite schema implementing spec §4 records.

local sqlite + blob dir (spec §4.1): single file, queryable, no server.
array/object fields are json text columns — sqlite json1 can query them when
needed, and the shape stays inspectable. f0/embedding/rhetorical fields exist
now, nullable, filled by later analysis stages (todo: spec §5 stage 5).
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
create table if not exists artist (
  id text primary key, name text not null unique, aliases_json text not null default '[]',
  rights_class text not null default 'private_only'
    check (rights_class in ('own','licensed','private_only','public_domain')),
  notes text, created_at text not null, source text);
create table if not exists song (
  id text primary key, artist_id text not null references artist(id),
  title text not null, album text, year integer,
  external_id text unique, audio_url text, permalink_url text,
  duration_s real, key_tonic text, key_mode text, tempo_bpm real,
  time_signature text, lyrics_text text, lyrics_source text,
  rights_class text not null default 'private_only',
  created_at text not null, source text);
create table if not exists blob (
  sha256 text primary key, ext text not null, bytes integer not null,
  created_at text not null);
create table if not exists stem (
  id text primary key, song_id text not null references song(id),
  kind text not null, blob_sha256 text not null references blob(sha256),
  sample_rate integer, channels integer, duration_s real,
  separation_json text, alignment_offset_s real not null default 0,
  created_at text not null, source text,
  unique (song_id, kind, blob_sha256));
create table if not exists phrase (
  id text primary key, stem_id text not null references stem(id),
  song_id text not null references song(id),
  artist_id text not null references artist(id),
  start_s real not null, end_s real not null,
  handle_pre_s real not null default 0, handle_post_s real not null default 0,
  text text not null, text_raw text, word_ids_json text not null default '[]',
  section text not null default 'unknown', section_index integer,
  line_index integer, syllable_count integer, stress_pattern text,
  duration_s real, onset_grid_json text,
  f0_median_hz real, f0_contour_json text, pitch_range_semitones real,
  key_degree_profile_json text,
  rms_db real, peak_db real, energy_class text,
  embedding_json text, rhetorical_tags_json text, sentiment_json text,
  separation_quality real, alignment_confidence real,
  usable integer not null default 1, unusable_reason text,
  repeat_group_id text, created_at text not null, source text, confidence real);
create table if not exists word (
  id text primary key, phrase_id text not null references phrase(id),
  stem_id text not null references stem(id),
  artist_id text not null references artist(id),
  start_s real not null, end_s real not null,
  handle_pre_s real not null default 0, handle_post_s real not null default 0,
  text text not null, lemma text, phonemes text,
  syllable_count integer, stress text,
  f0_median_hz real, duration_s real, rms_db real, peak_db real,
  energy_class text, position_in_phrase text,
  boundary_confidence real, created_at text not null, source text,
  confidence real);
create index if not exists idx_phrase_song on phrase(song_id, start_s);
create index if not exists idx_word_lemma on word(lemma);
create index if not exists idx_word_artist on word(artist_id, lemma);
create index if not exists idx_word_phrase_start on word(phrase_id, start_s);
create index if not exists idx_word_lemma_bare
  on word(replace(lemma, '''', ''));
create index if not exists idx_word_say_cover on word(
  lemma, artist_id, phrase_id, confidence, duration_s,
  start_s, end_s, rms_db, syllable_count, id);
create virtual table if not exists phrase_fts using fts5(text, content='phrase', content_rowid='rowid');
create table if not exists host_slot (
  id text primary key, host_song_id text not null references song(id),
  start_s real not null, end_s real not null, bar_start real, beat_length real,
  original_phrase_id text references phrase(id), slot_kind text not null,
  target_key text, target_tempo_bpm real, chord_context_json text,
  syllable_min integer, syllable_max integer, stress_template text,
  rhetorical_need text, created_at text not null, source text);
create table if not exists edl (
  id text primary key, title text, host_song_id text references song(id),
  created_by text, distribution_intent text not null default 'private'
    check (distribution_intent in ('private','share_private','publish')),
  render_params_json text, created_at text not null, source text);
create table if not exists edl_event (
  id text primary key, edl_id text not null references edl(id),
  slot_id text references host_slot(id), free_time_s real,
  source_phrase_id text references phrase(id), word_ids_json text,
  gain_db real not null default 0, pitch_shift_semitones real not null default 0,
  time_stretch_ratio real not null default 1, anchor text not null default 'beat',
  crossfade_pre_ms real, crossfade_post_ms real, reverb_send real,
  verdict text not null default 'pending', created_at text not null, source text);
create table if not exists verdict (
  id text primary key, edl_event_id text references edl_event(id),
  proposal_id text, verdict text not null check (verdict in ('keep','kill','maybe')),
  reason_tags_json text not null default '[]', note text,
  created_at text not null, source text);
create table if not exists ingest_stage (
  song_external_id text not null, stage text not null,
  status text not null check (status in ('running','done','failed')),
  detail_json text, started_at text, finished_at text, elapsed_s real,
  primary key (song_external_id, stage));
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


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys=on")
    conn.execute("pragma journal_mode=wal")
    return conn


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# indexes the say path depends on (dec 18 2026 hang: neighbor
# lookups in edl.resolve full-scanned 474k words twice per word,
# and apostrophe-fallback candidate lookup scanned the lemma
# index). existing dbs predate them; ensure once at service start,
# never per request. creation on the live corpus is seconds.
SAY_INDEXES = (
    "create index if not exists idx_word_phrase_start "
    "on word(phrase_id, start_s)",
    "create index if not exists idx_word_lemma_bare "
    "on word(replace(lemma, '''', ''))",
    # covering index for candidate load: common words have 10k+
    # instances; without it the join random-reads the 201mb db
    # (12.2s for one sentence on the box, 0.57s with it)
    "create index if not exists idx_word_say_cover on word("
    "lemma, artist_id, phrase_id, confidence, duration_s, "
    "start_s, end_s, rms_db, syllable_count, id)",
)


def ensure_say_indexes(conn: sqlite3.Connection) -> None:
    for stmt in SAY_INDEXES:
        conn.execute(stmt)
    conn.commit()
