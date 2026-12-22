"""bacalima adapter worker: audio -> timed phoneme inventory json.

runs under the venv that has onnxruntime (core stays stdlib-only, same
pattern as _transcribe_worker). only the inventory crosses back:
{model, model_sha256, phonemes:[{ipa,start_ms,end_ms,conf}]}.
no tiling, no lexicon, no invented spelling — spec boundary.

usage: python _phoneme_worker.py <audio> <out.json> <bacalima_root>
"""
import json
import sys
from pathlib import Path

audio, out, root = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, root)
from bacalima.audio import MODEL_SHA256, transcribe  # noqa: E402

result = transcribe(audio)
inventory = {
    "model": "wav2vec2-xlsr-53-espeak-cv-ft-int8",
    "model_sha256": MODEL_SHA256,
    "phonemes": [{"ipa": p["ipa"], "start_ms": p["start_ms"],
                  "end_ms": p["end_ms"], "conf": p["conf"]}
                 for p in result["phonemes"]],
}
Path(out).write_text(json.dumps(inventory))
