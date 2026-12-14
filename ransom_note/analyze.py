"""basic per-range analysis from a stem blob: rms/peak/energy class.

stems are mp3 since dec 14 2026 (oz: 128kbps is fine; source audio
is already a compressed stream, a wav stem is just a fatter copy of
itself). decoding goes through ffmpeg, which honors lame gapless
metadata, so word offsets in seconds land on the same samples.

f0 contour, embeddings, rhetorical tags are nullable columns for now
(spec §5 stage 5 todo) — they don't block the first track.
"""
import math
import subprocess
from array import array
from pathlib import Path


class StemAudio:
    """mono mixdown of a stem blob (mp3 or wav), decoded once via
    ffmpeg at 16k — plenty for rms/peak range stats, and a 30-minute
    spoken part stays ~57mb instead of ~160mb at 44.1k."""

    def __init__(self, path: Path):
        self.sample_rate = 16000
        self.channels = 1
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(path),
             "-ac", "1", "-ar", str(self.sample_rate),
             "-f", "s16le", "-"], capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg decode failed for {path}: {proc.stderr[-500:]}")
        samples = array("h")
        samples.frombytes(proc.stdout[:len(proc.stdout) // 2 * 2])
        self.samples = samples
        self.duration_s = len(samples) / self.sample_rate

    def range_stats(self, start_s: float, end_s: float) -> tuple[float | None, float | None]:
        """(rms_db, peak_db) relative to full scale; None for empty range."""
        a = max(0, int(start_s * self.sample_rate))
        b = min(len(self.samples), int(end_s * self.sample_rate))
        if b <= a:
            return None, None
        seg = self.samples[a:b]
        peak = max(abs(s) for s in seg) / 32768.0
        rms = math.sqrt(sum(s * s for s in seg) / len(seg)) / 32768.0
        rms_db = 20 * math.log10(rms) if rms > 0 else -120.0
        peak_db = 20 * math.log10(peak) if peak > 0 else -120.0
        return round(rms_db, 2), round(peak_db, 2)


# pre-dec-14 name; stems are mp3 now, wav still decodes fine
WavAudio = StemAudio


def energy_class(rms_db: float | None) -> str | None:
    """coarse vocal energy from rms; model-proposed, oz-correctable (spec §4.2)."""
    if rms_db is None:
        return None
    if rms_db < -38:
        return "whisper"
    if rms_db < -28:
        return "soft"
    if rms_db < -18:
        return "mid"
    if rms_db < -10:
        return "belt"
    return "scream"
