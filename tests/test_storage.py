"""tests: mp3 stem storage (oz dec 14 2026 — 128kbps mp3 stems, no
wav copies of already-compressed source audio).

run: python3 -m unittest discover tests
"""
import math
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ransom_note.analyze import StemAudio
from ransom_note.dsp import STEM_MP3_BITRATE, decode, encode_mp3
from ransom_note.ingest import Ingest, probe

SR = 44100


def write_wav(path: Path, seconds: float = 3.0, impulse_at: float | None = None):
    n = int(SR * seconds)
    frames = array("h", [int(8000 * math.sin(i / 10)) for i in range(n)])
    if impulse_at is not None:
        frames = array("h", bytes(2 * n))
        frames[int(impulse_at * SR)] = 30000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(frames.tobytes())


class TestMp3Stems(unittest.TestCase):
    def test_bitrate_is_128k(self):
        self.assertEqual(STEM_MP3_BITRATE, "128k")

    def test_encode_mp3_duration_and_gapless_offset(self):
        # word offsets are seconds into the stem; mp3 encoder delay
        # must not shift them. lame gapless metadata + ffmpeg decode
        # trims delay/padding — impulse stays on its sample.
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write_wav(d / "in.wav", 3.0, impulse_at=1.0)
            mp3 = encode_mp3(d / "in.wav", d / "out.mp3")
            self.assertLess(mp3.stat().st_size, (d / "in.wav").stat().st_size // 4)
            self.assertAlmostEqual(probe(mp3)["duration_s"], 3.0, delta=0.05)
            x = decode(mp3, SR)
            peak = int(abs(x[:, 0]).argmax())
            self.assertLessEqual(abs(peak - SR), 2)  # <=2 samples, not ~1105
            self.assertLessEqual(abs(len(x) - 3 * SR), 64)

    def test_stem_audio_reads_mp3(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write_wav(d / "in.wav", 2.0)
            audio = StemAudio(encode_mp3(d / "in.wav", d / "out.mp3"))
            self.assertAlmostEqual(audio.duration_s, 2.0, delta=0.05)
            rms, peak = audio.range_stats(0.1, 1.0)
            self.assertIsNotNone(rms)
            self.assertGreater(peak, -20)

    def test_separation_none_vocal_is_mix_blob(self):
        # no duplicate blob: vocal stem points at the mix blob itself
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write_wav(d / "lecture.wav", 1.0)
            ing = Ingest(d / "t.db", d / "blobs", d / "work")
            entry = {"external_id": "yt:watts", "artist": "Alan Watts",
                     "title": "Letting Go", "album": None,
                     "duration_ms": 1000,
                     "audio_url": (d / "lecture.wav").as_uri(),
                     "permalink_url": None, "rights_class": "private_only",
                     "separation": "none"}
            ing.register(entry)
            result = ing.separate(entry)
            stems = {r["kind"]: r["blob_sha256"] for r in ing.conn.execute(
                "select kind, blob_sha256 from stem")}
            self.assertEqual(stems["vocal"], stems["mix"])
            self.assertEqual(result["vocal_blob"], stems["mix"])
            self.assertEqual(
                ing.conn.execute("select count(*) from blob").fetchone()[0], 1)
            self.assertEqual(len(list((d / "blobs").iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
