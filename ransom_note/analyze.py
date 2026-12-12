"""basic per-range analysis from a 16-bit wav stem: rms/peak/energy class.

f0 contour, embeddings, rhetorical tags are nullable columns for now
(spec §5 stage 5 todo) — they don't block the first track.
"""
import math
import wave
from array import array
from pathlib import Path


class WavAudio:
    """mono mixdown of a wav file, loaded once, queried by time range."""

    def __init__(self, path: Path):
        with wave.open(str(path), "rb") as w:
            self.sample_rate = w.getframerate()
            self.channels = w.getnchannels()
            self.sampwidth = w.getsampwidth()
            frames = w.readframes(w.getnframes())
        if self.sampwidth != 2:
            raise ValueError(f"expected 16-bit wav, got sampwidth={self.sampwidth}")
        samples = array("h")
        samples.frombytes(frames)
        if self.channels > 1:  # mixdown
            mono = array("h", bytes(2 * (len(samples) // self.channels)))
            for i in range(len(mono)):
                mono[i] = sum(samples[i * self.channels:(i + 1) * self.channels]) // self.channels
            samples = mono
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
