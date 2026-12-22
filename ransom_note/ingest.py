"""ingest pipeline (spec §5): register -> separate -> transcribe -> segment -> verify.

resumable per stage: ingest_stage rows record done/failed + elapsed; re-running
skips finished stages unless --force-stage. heavy models run as subprocesses
in their own venvs, offline only — a missing weight is a hard error reported
to oz, never a download (approval-card spray rule).

usage:
  python3 -m ransom_note.ingest --track yt:YlwBeTDFnFo
  python3 -m ransom_note.ingest --all
  python3 -m ransom_note.ingest --track <id> --force-stage transcribe
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .analyze import StemAudio, energy_class
from .blobs import BlobStore
from .db import init_db, now_iso
from .dsp import STEM_MP3_BITRATE, encode_mp3
from .ids import new_ulid
from .segment import PHRASE_HANDLE_S, WORD_HANDLE_S, handles, segment_phrases, syllable_estimate

ROOT = Path(__file__).resolve().parent.parent
DEMUCS_PYTHON = Path.home() / "workspace/venvs/whisperx/bin/python"
WHISPER_PYTHON = Path.home() / "workspace/suno/whisper-venv/bin/python"
OFFLINE_ENV = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
               "HF_DATASETS_OFFLINE": "1"}
STAGES = ("register", "separate", "transcribe", "segment", "verify")


class Ingest:
    def __init__(self, db_path: Path, blob_root: Path, work_root: Path,
                 verify_adapter=None, lexicon=None):
        self.conn = init_db(db_path)
        self.blobs = BlobStore(blob_root)
        self.work = Path(work_root)
        self.work.mkdir(parents=True, exist_ok=True)
        # injectable for tests; defaults built lazily in verify stage
        self._verify_adapter = verify_adapter
        self._lexicon = lexicon

    # -- stage bookkeeping -------------------------------------------------
    def stage_done(self, ext_id: str, stage: str) -> bool:
        row = self.conn.execute(
            "select status from ingest_stage where song_external_id=? and stage=?",
            (ext_id, stage)).fetchone()
        return row is not None and row["status"] == "done"

    def run_stage(self, ext_id: str, stage: str, fn, force: bool) -> dict:
        if self.stage_done(ext_id, stage) and not force:
            print(f"  {stage}: done (skip)")
            return {}
        started, t0 = now_iso(), time.time()
        self.conn.execute(
            "insert or replace into ingest_stage values (?,?, 'running', null, ?, null, null)",
            (ext_id, stage, started))
        self.conn.commit()
        try:
            detail = fn() or {}
        except Exception as e:
            self.conn.execute(
                "update ingest_stage set status='failed', detail_json=?, finished_at=?,"
                " elapsed_s=? where song_external_id=? and stage=?",
                (json.dumps({"error": str(e)}), now_iso(), time.time() - t0, ext_id, stage))
            self.conn.commit()
            raise
        elapsed = time.time() - t0
        self.conn.execute(
            "update ingest_stage set status='done', detail_json=?, finished_at=?,"
            " elapsed_s=? where song_external_id=? and stage=?",
            (json.dumps(detail), now_iso(), elapsed, ext_id, stage))
        self.conn.commit()
        print(f"  {stage}: done in {elapsed:.1f}s {detail}")
        return detail

    # -- helpers ------------------------------------------------------------
    def song_row(self, ext_id: str):
        return self.conn.execute(
            "select * from song where external_id=?", (ext_id,)).fetchone()

    def stem_row(self, song_id: str, kind: str):
        return self.conn.execute(
            "select * from stem where song_id=? and kind=? order by created_at desc",
            (song_id, kind)).fetchone()

    def stem_path(self, stem) -> Path:
        """blob path for a stem row, whatever container it is stored as
        (mp3 stems since dec 14 2026; older wav stems still resolve)."""
        row = self.conn.execute("select ext from blob where sha256=?",
                                (stem["blob_sha256"],)).fetchone()
        if row is not None:
            return self.blobs.path_for(stem["blob_sha256"], row["ext"])
        return next(self.blobs.root.glob(stem["blob_sha256"] + ".*"))

    def add_stem_blob(self, song_id: str, kind: str, sha: str,
                      separation: dict | None) -> str:
        """stem row pointing at an existing blob (separation:none vocal
        stem IS the mix blob — no second copy of the same audio)."""
        existing = self.conn.execute(
            "select id from stem where song_id=? and kind=? and blob_sha256=?",
            (song_id, kind, sha)).fetchone()
        if existing:
            return existing["id"]
        row = self.conn.execute("select ext from blob where sha256=?",
                                (sha,)).fetchone()
        info = probe(self.blobs.path_for(sha, row["ext"])) if row else {}
        stem_id = new_ulid()
        self.conn.execute(
            "insert into stem values (?,?,?,?,?,?,?,?,?,?,?)",
            (stem_id, song_id, kind, sha, info.get("sample_rate"),
             info.get("channels"), info.get("duration_s"),
             json.dumps(separation) if separation else None, 0.0,
             now_iso(), "ingest"))
        self.conn.commit()
        return stem_id

    def add_blob(self, path: Path, ext: str) -> tuple[str, Path]:
        sha, dest, existed = self.blobs.put_file(path, ext)
        self.conn.execute(
            "insert or ignore into blob values (?,?,?,?)",
            (sha, ext.lstrip("."), dest.stat().st_size, now_iso()))
        return sha, dest

    def add_stem(self, song_id: str, kind: str, path: Path, ext: str,
                 separation: dict | None) -> str:
        sha, dest = self.add_blob(path, ext)
        info = probe(dest)
        existing = self.conn.execute(
            "select id from stem where song_id=? and kind=? and blob_sha256=?",
            (song_id, kind, sha)).fetchone()
        if existing:
            return existing["id"]
        stem_id = new_ulid()
        self.conn.execute(
            "insert into stem values (?,?,?,?,?,?,?,?,?,?,?)",
            (stem_id, song_id, kind, sha, info.get("sample_rate"),
             info.get("channels"), info.get("duration_s"),
             json.dumps(separation) if separation else None, 0.0,
             now_iso(), "ingest"))
        self.conn.commit()
        return stem_id

    # -- stages -------------------------------------------------------------
    def register(self, entry: dict) -> dict:
        ext_id = entry["external_id"]
        artist = self.conn.execute(
            "select id from artist where name=?", (entry["artist"],)).fetchone()
        if artist is None:
            artist_id = new_ulid()
            # filed_artist (channel name) is optional: v2 manifest omits it
            filed = entry.get("filed_artist") or entry["artist"]
            aliases = [filed] if filed != entry["artist"] else []
            self.conn.execute("insert into artist values (?,?,?,?,?,?,?)",
                              (artist_id, entry["artist"], json.dumps(aliases),
                               entry["rights_class"], None, now_iso(), "manifest"))
        else:
            artist_id = artist["id"]
        song = self.song_row(ext_id)
        if song is None:
            song_id = new_ulid()
            self.conn.execute(
                "insert into song (id,artist_id,title,album,external_id,audio_url,"
                "permalink_url,duration_s,rights_class,created_at,source)"
                " values (?,?,?,?,?,?,?,?,?,?,?)",
                (song_id, artist_id, entry["title"], entry.get("album"), ext_id,
                 entry["audio_url"], entry.get("permalink_url"),
                 (entry["duration_ms"] or 0) / 1000 or None,
                 entry["rights_class"], now_iso(), "manifest"))
            self.conn.commit()
        else:
            song_id = song["id"]
        mix = self.stem_row(song_id, "mix")
        if mix is not None:
            return {"song_id": song_id, "mix_blob": mix["blob_sha256"], "cached": True}
        ext = Path(entry["audio_url"].split("?")[0]).suffix or ".mp3"
        tmp = self.work / f"{ext_id.replace(':', '_')}{ext}"
        req = urllib.request.Request(entry["audio_url"],
                                     headers={"User-Agent": "audio-ransom-note-ingest"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        self.add_stem(song_id, "mix", tmp, ext,
                      {"method": "original", "source_url": entry["audio_url"]})
        tmp.unlink()
        mix = self.stem_row(song_id, "mix")
        return {"song_id": song_id, "mix_blob": mix["blob_sha256"],
                "bytes": self.blobs.path_for(mix["blob_sha256"], ext).stat().st_size}

    def separate(self, entry: dict) -> dict:
        song = self.song_row(entry["external_id"])
        mix = self.stem_row(song["id"], "mix")
        mix_path = self.stem_path(mix)
        if entry.get("separation") == "none":
            # spoken word (oz dec 13 2026): source is already a clean
            # vocal; demucs would only add artifacts. dec 14 2026 (oz):
            # the vocal stem is the mix blob itself, not a decoded wav
            # copy of it — same compressed audio, stored once.
            sep = {"method": "none",
                   "reason": "spoken word, source is clean vocal",
                   "storage": "mix-blob"}
            self.add_stem_blob(song["id"], "vocal", mix["blob_sha256"], sep)
            return {"vocal_blob": mix["blob_sha256"],
                    "separation": "none"}
        out = self.work / "demucs" / entry["external_id"].replace(":", "_")
        out.mkdir(parents=True, exist_ok=True)
        cmd = [str(DEMUCS_PYTHON), "-m", "demucs", "--two-stems=vocals",
               "-n", "htdemucs", "-o", str(out), str(mix_path)]
        proc = subprocess.run(cmd, env=OFFLINE_ENV, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"demucs failed: {proc.stderr[-2000:]}")
        found = {p.name: p for p in out.rglob("*.wav")}
        if "vocals.wav" not in found or "no_vocals.wav" not in found:
            raise RuntimeError(f"demucs output missing stems: {list(found)}")
        # stems stored as 128kbps mp3 (oz dec 14 2026): the mix they
        # came from is already a compressed stream; wav stems were
        # ~11x the bytes for no information the source had.
        sep = {"method": "demucs", "model": "htdemucs", "two_stems": "vocals",
               "storage": f"mp3-{STEM_MP3_BITRATE}"}
        for kind, name in (("vocal", "vocals.wav"),
                           ("instrumental", "no_vocals.wav")):
            mp3 = encode_mp3(found[name], out / f"{kind}.mp3")
            self.add_stem(song["id"], kind, mp3, "mp3", sep)
        # work copies are redundant once stems are in the blob store;
        # leaving them doubled the wav bill on disk (8.6gb by dec 14)
        shutil.rmtree(out, ignore_errors=True)
        return {"vocal_blob": self.stem_row(song["id"], "vocal")["blob_sha256"]}

    def transcribe(self, entry: dict) -> dict:
        song = self.song_row(entry["external_id"])
        vocal = self.stem_row(song["id"], "vocal")
        vocal_path = self.stem_path(vocal)  # mp3 stem; worker ffmpeg-decodes
        out = self.work / f"{entry['external_id'].replace(':', '_')}.transcript.json"
        worker = Path(__file__).parent / "_transcribe_worker.py"
        proc = subprocess.run([str(WHISPER_PYTHON), str(worker), str(vocal_path),
                               str(out), "small"],
                              env=OFFLINE_ENV, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"transcribe failed: {proc.stderr[-2000:]}")
        data = json.loads(out.read_text())
        return {"words": len(data["words"]), "segments": len(data["segments"]),
                "model": data["model"], "transcript": str(out)}

    def segment(self, entry: dict) -> dict:
        song = self.song_row(entry["external_id"])
        vocal = self.stem_row(song["id"], "vocal")
        transcript = self.work / f"{entry['external_id'].replace(':', '_')}.transcript.json"
        data = json.loads(transcript.read_text())
        audio = StemAudio(self.stem_path(vocal))
        phrases = segment_phrases(data["words"])
        # idempotent re-run: replace this stem's phrases/words from ingest
        old = [r["id"] for r in self.conn.execute(
            "select id from phrase where stem_id=? and source='ingest'", (vocal["id"],))]
        for pid in old:
            self.conn.execute("delete from word where phrase_id=?", (pid,))
            self.conn.execute("delete from phrase where id=?", (pid,))
        n_words = 0
        for li, words in enumerate(phrases):
            start, end = words[0]["start"], words[-1]["end"]
            prev_end = phrases[li - 1][-1]["end"] if li else None
            next_start = phrases[li + 1][0]["start"] if li + 1 < len(phrases) else None
            pre, post = handles(start, end, prev_end, next_start,
                                PHRASE_HANDLE_S, audio.duration_s)
            rms, peak = audio.range_stats(start, end)
            text = " ".join(w["text"] for w in words)
            phrase_id = new_ulid()
            conf = sum(w.get("prob", 0) for w in words) / len(words)
            self.conn.execute(
                "insert into phrase (id,stem_id,song_id,artist_id,start_s,end_s,"
                "handle_pre_s,handle_post_s,text,text_raw,word_ids_json,line_index,"
                "syllable_count,duration_s,rms_db,peak_db,energy_class,"
                "alignment_confidence,created_at,source,confidence)"
                " values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (phrase_id, vocal["id"], song["id"], song["artist_id"], start, end,
                 pre, post, text.lower(), text, "[]", li,
                 sum(syllable_estimate(w["text"]) for w in words),
                 round(end - start, 3), rms, peak, energy_class(rms),
                 round(conf, 4), now_iso(), "ingest", round(conf, 4)))
            word_ids = []
            for wi, w in enumerate(words):
                wpre, wpost = handles(
                    w["start"], w["end"],
                    words[wi - 1]["end"] if wi else None,
                    words[wi + 1]["start"] if wi + 1 < len(words) else None,
                    WORD_HANDLE_S, audio.duration_s)
                wrms, wpeak = audio.range_stats(w["start"], w["end"])
                wid = new_ulid()
                word_ids.append(wid)
                pos = ("only" if len(words) == 1 else "initial" if wi == 0
                       else "final" if wi == len(words) - 1 else "medial")
                self.conn.execute(
                    "insert into word (id,phrase_id,stem_id,artist_id,start_s,end_s,"
                    "handle_pre_s,handle_post_s,text,lemma,syllable_count,duration_s,"
                    "rms_db,peak_db,energy_class,position_in_phrase,"
                    "boundary_confidence,created_at,source,confidence)"
                    " values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (wid, phrase_id, vocal["id"], song["artist_id"],
                     w["start"], w["end"], wpre, wpost, w["text"],
                     re.sub(r"[^a-z']", "", w["text"].lower()) or None,
                     syllable_estimate(w["text"]),
                     round(w["end"] - w["start"], 3), wrms, wpeak,
                     energy_class(wrms), pos, w.get("prob"),
                     now_iso(), "ingest", w.get("prob")))
                n_words += 1
            self.conn.execute("update phrase set word_ids_json=? where id=?",
                              (json.dumps(word_ids), phrase_id))
        self.conn.execute("insert into phrase_fts(phrase_fts) values('rebuild')")
        self.conn.commit()
        return {"phrases": len(phrases), "words": n_words}

    def verify(self, entry: dict) -> dict:
        # phoneme verification (docs/phoneme-verification.md): one
        # bacalima inventory pass over the vocal stem, align, flag.
        # flag-only — boundaries/ranking/coverage untouched.
        from .verify import BacalimaAdapter, PronunciationLexicon, verify_stem
        song = self.song_row(entry["external_id"])
        vocal = self.stem_row(song["id"], "vocal")
        adapter = self._verify_adapter or BacalimaAdapter()
        lexicon = self._lexicon or PronunciationLexicon()
        return verify_stem(self.conn, vocal["id"], self.blobs,
                           adapter, lexicon)

    def ingest_track(self, entry: dict, force_stage: str | None = None,
                     skip_verify: bool = False) -> dict:
        print(f"{entry['artist']} — {entry['title']} ({entry['external_id']})")
        timings = {}
        stages = [s for s in STAGES if not (skip_verify and s == "verify")]
        for stage in stages:
            t0 = time.time()
            self.run_stage(entry["external_id"], stage,
                           lambda s=stage: getattr(self, s)(entry),
                           force=(force_stage == stage))
            timings[stage] = round(time.time() - t0, 1)
        return timings


def probe(path: Path) -> dict:
    """ffprobe: duration/sample_rate/channels, {} on failure."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout)
        stream = next((s for s in data.get("streams", [])
                       if s.get("codec_type") == "audio"), {})
        return {"duration_s": float(data["format"]["duration"]),
                "sample_rate": int(stream["sample_rate"]),
                "channels": int(stream["channels"])}
    except Exception:
        return {}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="audio ransom note ingest (spec §5)")
    ap.add_argument("--manifest", default=str(ROOT / "corpus-v1.json"))
    ap.add_argument("--db", default=str(ROOT / "ransom.db"))
    ap.add_argument("--blobs", default=str(ROOT / "blobs"))
    ap.add_argument("--work", default=str(ROOT / "work"))
    ap.add_argument("--track", help="external_id of one manifest track")
    ap.add_argument("--all", action="store_true", help="ingest every manifest track")
    ap.add_argument("--force-stage", choices=STAGES)
    ap.add_argument("--no-verify", action="store_true",
                    help="skip the phoneme verification stage "
                         "(environments without bacalima/model)")
    args = ap.parse_args(argv)
    manifest = json.loads(Path(args.manifest).read_text())
    entries = manifest["tracks"]
    if args.track:
        entries = [e for e in entries if e["external_id"] == args.track]
        if not entries:
            print(f"track {args.track} not in manifest", file=sys.stderr)
            return 2
    elif not args.all:
        entries = [e for e in entries if e.get("first_ingest")]
    ing = Ingest(Path(args.db), Path(args.blobs), Path(args.work))
    failures = 0
    for entry in entries:
        try:
            print(ing.ingest_track(entry, args.force_stage,
                                   skip_verify=args.no_verify))
        except Exception as e:
            failures += 1
            print(f"  FAILED: {e}", file=sys.stderr)
            if not args.all:
                return 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
