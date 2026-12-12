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
import subprocess
import sys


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
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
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
