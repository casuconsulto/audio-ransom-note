"""dsp primitives + stretch/pitch engines (spec §8).

audio is float32 numpy, shape (samples, channels), at the render sample
rate. decoding any blob goes through ffmpeg (mp3 mixes and stems;
128kbps mp3 stem storage since dec 14 2026, oz's call — the source
is already a compressed stream) —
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

import ctypes
import gc
import os
import subprocess
import wave
from pathlib import Path

import numpy as np

# one-box cap work (wave 3): every whole-mix operation runs in
# blocks of this many frames so a 60-word render's transient is
# block-sized, not mix-sized x4 float64 (heap inspection
# 2026-12-23: true-peak fallback alone was ~7mb per second).
BLOCK_FRAMES = 1 << 15


def malloc_trim() -> None:
    """gc + return freed arena pages to the os. render transients
    otherwise stay resident (then swapped) for the life of the
    process — footprint = historical peak, not live data."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def decode(path: Path, sr: int, start_s: float = 0.0,
           duration_s: float | None = None) -> np.ndarray:
    """decode (a window of) an audio file to float32 stereo at sr.

    -ss before -i is fast but sample-inaccurate on mp3; accuracy matters
    for extraction, so seek after decode when a start is given. but
    accurate-seek-only decodes the whole stem from 0 to the word —
    seconds per word on the 1gb box, 30s for a 9-word sentence
    (dec 18 2026). compromise: coarse input seek to 2s before the
    window (mp3 frame error is ~26ms, well inside the margin),
    then accurate output seek for the remaining 2s."""
    cmd = ["ffmpeg", "-v", "error"]
    if start_s > 2.0:
        cmd += ["-ss", f"{start_s - 2.0:.6f}", "-i", str(path),
                "-ss", "2.000000"]
    else:
        cmd += ["-i", str(path)]
        if start_s:
            cmd += ["-ss", f"{start_s:.6f}"]
    if duration_s:
        cmd += ["-t", f"{duration_s:.6f}"]
    cmd += ["-ac", "2", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    x = np.frombuffer(out, dtype=np.float32)
    return x.reshape(-1, 2).copy()


STEM_MP3_BITRATE = "128k"  # oz dec 14 2026: 128kbps is fine for stems


def encode_mp3(src: Path, dst: Path, bitrate: str = STEM_MP3_BITRATE) -> Path:
    """encode an audio file to mp3 (libmp3lame, gapless metadata on by
    default — ffmpeg decode trims encoder delay/padding, verified
    sample-exact on an impulse test dec 14 2026, so second-based word
    offsets do not shift)."""
    proc = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src),
         "-vn", "-codec:a", "libmp3lame", "-b:a", bitrate, str(dst)],
        capture_output=True, text=True)
    if proc.returncode != 0 or not Path(dst).exists():
        raise RuntimeError(f"mp3 encode failed for {src}: {proc.stderr[-1000:]}")
    return Path(dst)


def write_wav(path: Path, x: np.ndarray, sr: int) -> None:
    """16-bit pcm wav, streamed in blocks (no whole-mix clip /
    multiply / astype copies). deterministic bytes."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        for lo in range(0, len(x), BLOCK_FRAMES):
            block = np.clip(x[lo:lo + BLOCK_FRAMES], -1.0, 1.0)
            block *= 32767.0
            w.writeframes(block.astype("<i2").tobytes())


def rms_db(x: np.ndarray) -> float:
    """blockwise: float64 accumulation, no whole-mix float64 copy."""
    if x.size == 0:
        return -120.0
    ss = 0.0
    for lo in range(0, len(x), BLOCK_FRAMES):
        block = x[lo:lo + BLOCK_FRAMES].astype(np.float64)
        ss += float(np.sum(block * block))
    r = float(np.sqrt(ss / x.size))
    return 20 * np.log10(r) if r > 0 else -120.0


def db_to_lin(db: float) -> float:
    return float(10 ** (db / 20))


def choose_cut(x: np.ndarray, sr: int, lo_s: float, hi_s: float) -> float:
    """pick a cut time inside [lo_s, hi_s] (seconds into x): energy
    minimum in 5ms windows, snapped to the nearest zero crossing of the
    mono sum. spec §4.3/§8.2 — the handle is negotiable, use evidence."""
    lo, hi = int(lo_s * sr), int(hi_s * sr)
    lo, hi = max(0, lo), min(len(x), max(lo + 1, hi))
    mono = x[lo:hi].mean(axis=1, dtype=np.float32)
    win = max(1, int(0.005 * sr))
    if len(mono) <= win:
        idx = int(np.argmin(np.abs(mono)))
    else:
        energy = np.convolve(mono ** 2, np.ones(win, dtype=np.float32) / win, mode="valid")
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
    env = np.ones(n, dtype=np.float32)
    for start, end, db in spans:
        if db <= 0:
            continue
        target = db_to_lin(-db)
        a, r = int(attack_ms / 1000 * sr), int(release_ms / 1000 * sr)
        s0, s1 = max(0, start - a), min(n, end + r)
        seg = np.full(s1 - s0, target, dtype=np.float32)
        if start > s0:
            seg[:start - s0] = np.linspace(1.0, target, start - s0, dtype=np.float32)
        if end < s1:
            seg[end - s0:] = np.linspace(target, 1.0, s1 - end, dtype=np.float32)
        env[s0:s1] = np.minimum(env[s0:s1], seg)
    return env


def true_peak_db(x: np.ndarray, oversample: int = 4) -> float:
    """inter-sample peak estimate via polyphase oversampling,
    blockwise with a halo so the 4x upsampled mix is never
    materialized whole (the 2026-12-23 heap peak: ~7mb/s float64
    on the no-scipy fallback). scipy when available; numpy linear
    interp fallback where it isn't (cloudzy runs without scipy;
    interp underestimates slightly, ceiling still conservative
    enough at -1db)."""
    if x.size == 0:
        return -120.0
    n = x.shape[0]
    halo = 64
    # scipy is opt-in: importing it costs ~40mb resident in the
    # render worker, and the canonical box never had it — interp
    # is the mastering the live renders already use. set
    # RANSOM_TRUE_PEAK_SCIPY=1 for the polyphase estimate.
    resample_poly = None
    if os.environ.get("RANSOM_TRUE_PEAK_SCIPY") == "1":
        try:
            from scipy.signal import resample_poly
        except ImportError:
            resample_poly = None
    peak = 0.0
    for lo in range(0, n, BLOCK_FRAMES):
        hi = min(n, lo + BLOCK_FRAMES)
        a, b = max(0, lo - halo), min(n, hi + halo)
        if resample_poly is not None:
            up = resample_poly(x[a:b].astype(np.float64),
                               oversample, 1, axis=0)
            # trim the halo's upsampled frames; edges keep theirs
            t0 = (lo - a) * oversample
            t1 = t0 + (hi - lo) * oversample
            up = up[t0:t1]
        else:
            # same global interp grid as the old whole-mix version,
            # evaluated one block at a time in float32
            steps = (hi - lo) * oversample
            pos = (np.arange(steps, dtype=np.float64)
                   + lo * oversample) * (n - 1) / max(1, n * oversample - 1)
            idx = np.arange(a, b, dtype=np.float64)
            up = np.stack([np.interp(pos, idx, x[a:b, c])
                           for c in range(x.shape[1])], axis=1)
        if up.size:
            peak = max(peak, float(np.max(np.abs(up))))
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


# --- boundary extension (say mode, oz dec 12 2026) -----------------------
# whisper word ends are approximate and sung legato tails bleed past
# them; cutting at core_end (+ a ~14ms average word handle) chops words
# audibly. these find where the tail actually decays to a floor
# relative to the core's own peak, so the slice can extend into its
# post-handle (and a little pre-handle for clipped onsets) instead.

def _window_rms_db(x: np.ndarray, sr: int, win_ms: float = 5.0) -> np.ndarray:
    """rms db per non-overlapping window of the mono sum."""
    mono = x.mean(axis=1, dtype=np.float32) if x.ndim == 2 else x.astype(np.float32)
    win = max(1, int(win_ms / 1000 * sr))
    n = len(mono) // win
    if n == 0:
        return np.array([-120.0])
    frames = mono[:n * win].reshape(n, win)
    rms = np.sqrt(np.sum(frames ** 2, axis=1, dtype=np.float64) / win)
    return 20 * np.log10(np.maximum(rms, 1e-9))


def tail_cut_s(x: np.ndarray, sr: int, core_end_s: float, max_end_s: float,
               floor_db: float = -40.0, win_ms: float = 5.0,
               min_tail_s: float = 0.050) -> float:
    """where a word tail has decayed: first point at/after core_end_s
    where window rms stays below (core peak window rms + floor_db) for
    three consecutive windows. never before core_end_s, never past
    max_end_s (the cap / next-word bound the caller computed). a tail
    that never decays (hard cut, next word legato) lands on the cap.

    affricate guard (oz dec 13 2026, truncated "bitch" -> "BI"):
    whisper often ends a word inside the closure of its final
    affricate/fricative (/tʃ/ in bitch, /s/, /f/...). what follows
    the core is then a near-silent closure dip, then the frication
    burst — which the old logic read as (a) decayed below floor, or
    (b) a trough + next-word attack, and cut before the burst, i.e.
    before the consonant that makes the word. so: no cut at all in
    the first min_tail_s (50ms) past the core — a closure dip that
    early is given the chance to burst — and the trough/next-word
    cut additionally requires the rise to be sustained and loud
    (two windows > trough+12db and within 10db of the core peak),
    not a lone frication window. cost: up to 50ms of silence/next
    onset can ride along on genuinely finished words; the join
    crossfade and edge fades absorb it, and a clipped consonant is
    worse than a soft join."""
    if max_end_s <= core_end_s:
        return core_end_s
    levels = _window_rms_db(x, sr, win_ms)
    win_s = win_ms / 1000
    core_windows = max(1, int(core_end_s / win_s))
    ref = float(np.max(levels[:core_windows]))
    if ref <= -100:
        return core_end_s
    threshold = ref + floor_db
    start = int(core_end_s / win_s)
    earliest = start + int(min_tail_s / win_s)
    local_min, local_min_i = float("inf"), start
    for i in range(start, len(levels) - 2):
        if i == earliest:
            # trough tracking starts after the affricate guard window:
            # an early closure dip must not become the trough a later
            # rise gets cut back to.
            local_min, local_min_i = float("inf"), i
        if levels[i] < local_min:
            local_min, local_min_i = float(levels[i]), i
        if i < earliest:
            continue
        if (levels[i] < threshold and levels[i + 1] < threshold
                and levels[i + 2] < threshold):
            return min(max_end_s, max(core_end_s, (i + 1) * win_s))
        # next-word attack: energy fell well below the core then
        # rises hard and stays up — that rise is the following word
        # in the source, not this tail. cut at the trough before it.
        # (whisper word boundaries are usually contiguous — median
        # neighbor gap in corpus v1+v2 is 0s — so bounding extension
        # at next_start would make it a no-op for ~87% of words;
        # trough detection is the bound that actually works. the
        # sustained+loud requirement is the affricate guard above:
        # a /tʃ/ burst after its closure dip must not trigger this.)
        if (local_min_i >= earliest
                and local_min < ref - 12
                and levels[i] > local_min + 12
                and levels[i + 1] > local_min + 12
                and levels[i] > ref - 10):
            return min(max_end_s, max(core_end_s, (local_min_i + 1) * win_s))
    return max_end_s


def onset_cut_s(x: np.ndarray, sr: int, core_start_s: float,
                min_start_s: float, floor_db: float = -40.0,
                win_ms: float = 5.0) -> float:
    """conservative clipped-onset recovery: walk backwards from
    core_start_s while windows stay above the floor (energy the
    timestamp cut into); stop at the first quiet window or at
    min_start_s (cap / previous-word bound). quiet pre-roll means no
    extension — returns core_start_s."""
    if min_start_s >= core_start_s:
        return core_start_s
    levels = _window_rms_db(x, sr, win_ms)
    win_s = win_ms / 1000
    core_lo = int(core_start_s / win_s)
    ref = float(np.max(levels[core_lo:])) if core_lo < len(levels) else -120.0
    if ref <= -100:
        return core_start_s
    threshold = ref + floor_db
    i = core_lo - 1
    earliest = int(min_start_s / win_s)
    while i >= earliest and i >= 0 and levels[i] >= threshold:
        i -= 1
    if i == core_lo - 1:
        return core_start_s  # quiet right before the core: nothing clipped
    return max(min_start_s, (i + 1) * win_s)


def apply_overlap_crossfade(prev: np.ndarray, nxt: np.ndarray,
                            overlap: int) -> tuple[np.ndarray, np.ndarray]:
    """equal-power crossfade over the region where two consecutive
    slices overlap in the mix: prev's last `overlap` samples fade out,
    nxt's first `overlap` fade in. returns copies; lengths unchanged,
    so placement/timing is untouched — only the join softens."""
    n = min(overlap, len(prev), len(nxt))
    if n < 2:
        return prev, nxt
    fin, fout = equal_power_fade(n)
    prev = prev.copy()
    nxt = nxt.copy()
    prev[-n:] *= fout[:, None]
    nxt[:n] *= fin[:, None]
    return prev, nxt
