#!/usr/bin/env python3
"""transcribe worker — runs inside the whisper venv, standalone (no package
imports). faster-whisper, word timestamps, offline only: model must already
be cached; HF_HUB_OFFLINE is set by the caller and a cache miss is an error,
never a download. usage: _transcribe_worker.py <wav> <out.json> [model]

audio is decoded with ffmpeg to 16k mono float32 and passed as an array:
faster-whisper's own decode path (PyAV) is version-incompatible in this venv
(av.open metadata_errors), a known trap from the lyric-video work.
"""
import json
import os
import subprocess
import sys
from pathlib import Path


def resolve_model(model_name: str) -> str:
    """model name -> local hf snapshot dir, bypassing hub cache resolution.

    dec 16 2026: hub lookup under HF_HUB_OFFLINE intermittently raised
    LocalEntryNotFoundError for a complete cached snapshot, terminally
    failing a track. a direct path never touches the hub. falls back to
    the bare name (loud offline error) when no snapshot is on disk.
    """
    if Path(model_name).is_dir():
        return model_name
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    repo = hub / f"models--Systran--faster-whisper-{model_name}"
    snapshots = repo / "snapshots"
    if snapshots.is_dir():
        ref = repo / "refs" / "main"
        if ref.is_file():
            pinned = snapshots / ref.read_text().strip()
            if (pinned / "model.bin").is_file():
                return str(pinned)
        for snap in sorted(snapshots.iterdir()):
            if (snap / "model.bin").is_file():
                return str(snap)
    return model_name


def decode_16k_mono(path: str):
    import numpy as np
    proc = subprocess.run(
        ["ffmpeg", "-v", "quiet", "-i", path, "-ac", "1", "-ar", "16000",
         "-f", "f32le", "-"], capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg decode failed: {proc.stderr[-500:]}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def main() -> None:
    wav, out = sys.argv[1], sys.argv[2]
    model_name = sys.argv[3] if len(sys.argv) > 3 else "small"
    from faster_whisper import WhisperModel
    model = WhisperModel(resolve_model(model_name), device="cpu", compute_type="int8")
    audio = decode_16k_mono(wav)
    segments, info = model.transcribe(
        audio, language="en", word_timestamps=True, vad_filter=False,
        beam_size=5, condition_on_previous_text=False)
    words, segs = [], []
    for i, seg in enumerate(segments):
        segs.append({"start": seg.start, "end": seg.end, "text": seg.text.strip(),
                     "avg_logprob": seg.avg_logprob,
                     "no_speech_prob": seg.no_speech_prob})
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append({"text": text, "start": round(w.start, 3),
                              "end": round(w.end, 3),
                              "prob": round(w.probability, 4), "segment": i})
    json.dump({"model": f"faster-whisper-{model_name}",
               "language": info.language,
               "language_probability": info.language_probability,
               "segments": segs, "words": words}, open(out, "w"), indent=1)
    print(f"{len(words)} words, {len(segs)} segments")


if __name__ == "__main__":
    main()
