"""tests: transcribe worker model resolution (offline, no hub lookup).

dec 16 2026: hf hub cache resolution under HF_HUB_OFFLINE intermittently
raised LocalEntryNotFoundError for a complete cached snapshot. the worker
now resolves the snapshot dir directly and only falls back to the bare
name (loud error) when nothing is cached.
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "_transcribe_worker", ROOT / "ransom_note" / "_transcribe_worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def make_cache(root: Path, name="small", snap="abc123", ref=None, model_bin=True):
    repo = root / "hub" / f"models--Systran--faster-whisper-{name}"
    s = repo / "snapshots" / snap
    s.mkdir(parents=True)
    if model_bin:
        (s / "model.bin").write_bytes(b"x")
    if ref is not None:
        (repo / "refs").mkdir()
        (repo / "refs" / "main").write_text(ref)
    return s


class TestResolveModel(unittest.TestCase):
    def resolve(self, root, name="small"):
        with mock.patch.dict(os.environ, {"HF_HOME": str(root)}):
            return worker.resolve_model(name)

    def test_snapshot_dir_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            snap = make_cache(Path(d))
            self.assertEqual(self.resolve(Path(d)), str(snap))

    def test_refs_main_pinned_over_others(self):
        with tempfile.TemporaryDirectory() as d:
            make_cache(Path(d), snap="aaa")
            pinned = make_cache(Path(d), snap="zzz", ref="zzz")
            self.assertEqual(self.resolve(Path(d)), str(pinned))

    def test_missing_cache_falls_back_to_name(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.resolve(Path(d)), "small")

    def test_snapshot_without_model_bin_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            make_cache(Path(d), model_bin=False)
            self.assertEqual(self.resolve(Path(d)), "small")

    def test_explicit_path_passes_through(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(worker.resolve_model(d), d)


if __name__ == "__main__":
    unittest.main()
