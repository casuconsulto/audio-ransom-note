"""dsp primitives + stretch/pitch engines (spec §8).

audio is float32 numpy, shape (samples, channels), at the render sample
rate. decoding any blob goes through ffmpeg (mp3 mixes, wav stems) —
no soundfile/librosa dependency: neither is installed on this vm
(checked dec 12, 2026: system python has numpy/scipy/yaml; whisperx
venv has soundfile but no librosa; nothing has pyrubberband).

engines, one interface — stretch_and_pitch(x, sr, ratio, semitones):
  rubberband    ffmpeg's rubberband filter (librubberband is linked
                into the vm's ffmpeg 8.1.2 — the quality candidate,
                spec §8.3). formant handling: rubberband default.
  ffmpeg        asetrate (pitch+tempo together) + atempo correction.
                the cheap classic; formants move with pitch.
  phasevocoder  small numpy phase vocoder written here because librosa
                is not installed and downloads are out of bounds.
                same algorithm family as librosa.effects; when librosa
                lands, it can slot behind this name. §13.5 pick-by-ear
                stays open — v0 makes comparison possible, not decided.

ratio > 1 means longer (slower). all engines deterministic.
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np


def decode(path: Path, sr: int, start_s: float = 0.0,
           duration_s: float | None = None) -> np.ndarray:
    """decode (a window of) an audio file to float32 stereo at sr.

    -ss before -i is fast but sample-inaccurate on mp3; accuracy matters
    for extraction, so seek after decode when a start is given."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path)]
    if start_s:
        cmd += ["-ss", f"{start_s:.6f}"]
    if duration_s:
        cmd += ["-t", f"{duration_s:.6f}"]
    cmd += ["-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    x = np.frombuffer(out, dtype=np.float32)
    return x.reshape(-1, 2).copy()


def write_wav(path: Path, x: np.ndarray, sr: int) -> None:
    """16-bit pcm wav. deterministic bytes for deterministic input."""
    pcm = np.clip(x, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def rms_db(x: np.ndarray) -> float:
    if x.size == 0:
        return -120.0
    r = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
    return 20 * np.log10(r) if r > 0 else -120.0


def db_to_lin(db: float) -> float:
    return float(10 ** (db / 20))


def choose_cut(x: np.ndarray, sr: int, lo_s: float, hi_s: float) -> float:
    """pick a cut time inside [lo_s, hi_s] (seconds into x): energy
    minimum in 5ms windows, snapped to the nearest zero crossing of the
    mono sum. spec §4.3/§8.2 — the handle is negotiable, use evidence."""
    lo, hi = int(lo_s * sr), int(hi_s * sr)
    lo, hi = max(0, lo), min(len(x), max(lo + 1, hi))
    mono = x[lo:hi].mean(axis=1).astype(np.float64)
    win = max(1, int(0.005 * sr))
    if len(mono) <= win:
        idx = int(np.argmin(np.abs(mono)))
    else:
        energy = np.convolve(mono ** 2, np.ones(win) / win, mode="valid")
        idx = int(np.argmin(energy)) + win // 2
    # snap to zero crossing within +-2ms
    span = int(0.002 * sr)
    a, b = max(0, idx - span), min(len(mono) - 1, idx + span)
    crossings = np.where(np.diff(np.signbit(mono[a:b + 1])))[0]
    if len(crossings):
        idx = a + int(crossings[np.argmin(np.abs(crossings - (idx - a)))])
    return (lo + idx) / sr


def equal_power_fade(n: int) -> tuple[np.ndarray, np.ndarray]:
    """(fade_in, fade_out) equal-power curves, length n."""
    t = np.linspace(0, np.pi / 2, n, dtype=np.float64)
    return np.sin(t).astype(np.float32), np.cos(t).astype(np.float32)


def apply_edge_fades(x: np.ndarray, sr: int, pre_ms: float,
                     post_ms: float) -> np.ndarray:
    """equal-power fades at both edges (spec §8.7, 5-40ms typical)."""
    y = x.copy()
    for ms, head in ((pre_ms, True), (post_ms, False)):
        n = min(len(y), int(ms / 1000 * sr))
        if n < 2:
            continue
        fin, fout = equal_power_fade(n)
        curve = (fin if head else fout)[:, None]
        if head:
            y[:n] *= curve
        else:
            y[-n:] *= curve
    return y


def duck_envelope(n: int, sr: int, spans: list[tuple[int, int, float]],
                  attack_ms: float = 30.0, release_ms: float = 120.0) -> np.ndarray:
    """host-bed gain envelope: duck by span db inside each (start, end)
    sample span, smoothed attack/release (spec §8.7)."""
    env = np.ones(n, dtype=np.float64)
    for start, end, db in spans:
        if db <= 0:
            continue
        target = db_to_lin(-db)
        a, r = int(attack_ms / 1000 * sr), int(release_ms / 1000 * sr)
        s0, s1 = max(0, start - a), min(n, end + r)
        seg = np.full(s1 - s0, target)
        if start > s0:
            seg[:start - s0] = np.linspace(1.0, target, start - s0)
        if end < s1:
            seg[end - s0:] = np.linspace(target, 1.0, s1 - end)
        env[s0:s1] = np.minimum(env[s0:s1], seg)
    return env.astype(np.float32)


def true_peak_db(x: np.ndarray, oversample: int = 4) -> float:
    """inter-sample peak estimate via polyphase oversampling.

    scipy when available; numpy linear-interp fallback where it
    isn't (the cloudzy box runs the web service without scipy —
    dec 12, 2026; interp underestimates slightly, ceiling still
    conservative enough at -1db)."""
    if x.size == 0:
        return -120.0
    try:
        from scipy.signal import resample_poly
        up = resample_poly(x.astype(np.float64), oversample, 1, axis=0)
    except ImportError:
        n = x.shape[0]
        pos = np.linspace(0, n - 1, n * oversample)
        up = np.stack([np.interp(pos, np.arange(n), x[:, c])
                       for c in range(x.shape[1])], axis=1)
    peak = float(np.max(np.abs(up))) if up.size else 0.0
    return 20 * np.log10(peak) if peak > 0 else -120.0


# --- engines -------------------------------------------------------------

def _ffmpeg_filter(x: np.ndarray, sr: int, filt: str) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-f", "f32le", "-ac", "2", "-ar", str(sr),
           "-i", "-", "-af", filt, "-ac", "2", "-ar", str(sr),
           "-f", "f32le", "-"]
    out = subprocess.run(cmd, input=x.astype(np.float32).tobytes(),
                         capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32).reshape(-1, 2).copy()


def _atempo_chain(ratio: float) -> str:
    """atempo accepts 0.5-100 per instance in modern ffmpeg; chain anyway
    for safety at extremes. atempo tempo>1 = faster = shorter, so the
    tempo for output/input length ratio r is 1/r."""
    tempo = 1.0 / ratio
    parts = []
    while tempo < 0.5:
        parts.append("atempo=0.5")
        tempo /= 0.5
    while tempo > 2.0:
        parts.append("atempo=2.0")
        tempo /= 2.0
    parts.append(f"atempo={tempo:.6f}")
    return ",".join(parts)


def engine_rubberband(x, sr, ratio, semitones):
    if abs(ratio - 1) < 1e-6 and abs(semitones) < 1e-6:
        return x.copy()
    pitch = 2 ** (semitones / 12)
    return _ffmpeg_filter(x, sr, f"rubberband=tempo={1/ratio:.6f}:pitch={pitch:.6f}")


def engine_ffmpeg(x, sr, ratio, semitones):
    if abs(ratio - 1) < 1e-6 and abs(semitones) < 1e-6:
        return x.copy()
    pitch = 2 ** (semitones / 12)
    # asetrate scales pitch and tempo by `pitch`; then atempo must undo
    # the tempo part and apply the wanted ratio: total length factor
    # after asetrate is 1/pitch, so atempo ratio needed = ratio*pitch.
    filt = f"asetrate={sr}*{pitch:.6f},aresample={sr}," + _atempo_chain(ratio * pitch)
    return _ffmpeg_filter(x, sr, filt)


def _pv_stretch_channel(x: np.ndarray, ratio: float, n_fft=2048, hop=512):
    """classic phase vocoder time-stretch, one channel, ratio>1 longer."""
    if abs(ratio - 1) < 1e-6 or len(x) < n_fft:
        return x.copy()
    win = np.hanning(n_fft)
    frames = []
    for start in range(0, len(x) - n_fft, hop):
        frames.append(np.fft.rfft(x[start:start + n_fft] * win))
    if not frames:
        return x.copy()
    spec = np.array(frames).T  # freq x time
    n_bins, n_frames = spec.shape
    out_frames = max(1, int(round(n_frames * ratio)))
    out = np.zeros((n_bins, out_frames), dtype=complex)
    phase = np.angle(spec[:, 0])
    expected = 2 * np.pi * hop * np.arange(n_bins) / n_fft
    for n in range(out_frames):
        pos = n / ratio
        i = min(int(pos), n_frames - 2) if n_frames > 1 else 0
        frac = pos - i
        mag = (1 - frac) * np.abs(spec[:, i]) + frac * np.abs(spec[:, i + 1])
        if n > 0:
            delta = np.angle(spec[:, i + 1]) - np.angle(spec[:, i]) - expected
            delta -= 2 * np.pi * np.round(delta / (2 * np.pi))
            phase = phase + expected + delta
        out[:, n] = mag * np.exp(1j * phase)
    y = np.zeros((out_frames - 1) * hop + n_fft)
    norm = np.zeros_like(y)
    for n in range(out_frames):
        seg = np.fft.irfft(out[:, n], n_fft) * win
        y[n * hop:n * hop + n_fft] += seg
        norm[n * hop:n * hop + n_fft] += win ** 2
    norm[norm < 1e-8] = 1.0
    return (y / norm).astype(np.float32)


def engine_phasevocoder(x, sr, ratio, semitones):
    """pv stretch + resample for pitch. librosa stand-in (see module doc)."""
    if abs(ratio - 1) < 1e-6 and abs(semitones) < 1e-6:
        return x.copy()
    pitch = 2 ** (semitones / 12)
    # stretch by ratio*pitch, then resample down/up by pitch -> pitch
    # shifts, length lands at ratio. resample via linear interp on a
    # fine grid (adequate for a comparison engine, not the quality path).
    chans = [_pv_stretch_channel(x[:, c].astype(np.float64), ratio * pitch)
             for c in range(x.shape[1])]
    stretched = np.stack(chans, axis=1)
    if abs(pitch - 1) > 1e-6:
        n_out = int(round(len(stretched) / pitch))
        idx = np.linspace(0, len(stretched) - 1, n_out)
        lo = np.floor(idx).astype(int)
        hi = np.minimum(lo + 1, len(stretched) - 1)
        frac = (idx - lo)[:, None]
        stretched = (stretched[lo] * (1 - frac) + stretched[hi] * frac)
    return stretched.astype(np.float32)


ENGINES = {
    "rubberband": engine_rubberband,
    "ffmpeg": engine_ffmpeg,
    "phasevocoder": engine_phasevocoder,
}


def stretch_and_pitch(engine: str, x: np.ndarray, sr: int, ratio: float,
                      semitones: float) -> np.ndarray:
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}, have {sorted(ENGINES)}")
    return ENGINES[engine](x, sr, ratio, semitones)
