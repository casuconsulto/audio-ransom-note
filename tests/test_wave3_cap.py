"""one-box wave 3 cap work: chunked dsp equivalence, render
worker subprocess protocol, tenant adapter prefix/env.

chunked dsp must be byte/value-identical to the whole-mix
formulas it replaced (renders are cached by edl hash; a silent
mastering change would fork the cache). the worker test runs
against the real corpus when present, like test_web's say test.
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
os.environ.setdefault(
    "RANSOM_PASSCODE_HASH", hashlib.sha256(b"test-pass").hexdigest())
from ransom_note import dsp  # noqa: E402
import server  # noqa: E402


def _mix(secs=18.0, seed=7):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((int(secs * 44100), 2))
            * 0.3).astype(np.float32)


class TestChunkedDsp(unittest.TestCase):
    def test_rms_matches_whole_mix(self):
        for secs in (0.1, 2.0, 18.0):
            x = _mix(secs)
            want = 20 * np.log10(
                np.sqrt(np.mean(x.astype(np.float64) ** 2)))
            self.assertAlmostEqual(dsp.rms_db(x), want, places=9)

    def test_true_peak_matches_whole_mix(self):
        x = _mix(2.0)
        # default estimator is chunked linear interp (scipy is
        # opt-in; its import busts the render worker's budget)
        n = x.shape[0]
        pos = np.linspace(0, n - 1, n * 4)
        up = np.stack([np.interp(pos, np.arange(n), x[:, c])
                       for c in range(2)], axis=1)
        want = 20 * np.log10(np.max(np.abs(up)))
        self.assertAlmostEqual(dsp.true_peak_db(x), want, places=6)

    def test_write_wav_bytes_identical(self):
        x = _mix(5.0)
        with tempfile.TemporaryDirectory() as d:
            dsp.write_wav(Path(d) / "a.wav", x, 44100)
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
            with wave.open(str(Path(d) / "b.wav"), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(44100)
                w.writeframes(pcm.tobytes())
            self.assertEqual((Path(d) / "a.wav").read_bytes(),
                             (Path(d) / "b.wav").read_bytes())

    def test_empty(self):
        empty = np.zeros((0, 2), dtype=np.float32)
        self.assertEqual(dsp.rms_db(empty), -120.0)
        self.assertEqual(dsp.true_peak_db(empty), -120.0)


@unittest.skipUnless((ROOT / "ransom.db").exists()
                     and (ROOT / "blobs").exists(),
                     "corpus db/blobs not present")
class TestRenderWorker(unittest.TestCase):
    def test_say_via_subprocess(self):
        payload = server.say_sentence("we never love the money",
                                      seed=7)
        self.assertGreater(payload["duration_s"], 0)
        self.assertTrue(payload["audio_url"].startswith("/renders/"))
        self.assertEqual(payload["seed"], 7)

    def test_worker_value_errors(self):
        with self.assertRaises(ValueError):
            server.say_sentence("!!!")
        with self.assertRaises(ValueError):
            server.say_sentence("money", engine="nope")
        with self.assertRaises(ValueError):
            server.say_sentence(" ".join(["money"] * 61))

    def test_api_process_never_imports_numpy(self):
        # the cap-40 contract: say must not pull numpy (or the
        # render stack) into the api tenant process. checked in a
        # fresh interpreter because this suite imports numpy.
        import subprocess
        code = (
            "import sys, hashlib, os;"
            "sys.path.insert(0, %r); sys.path.insert(0, %r);"
            "os.environ['RANSOM_PASSCODE_HASH']="
            "hashlib.sha256(b'x').hexdigest();"
            "import server;"
            "p = server.say_sentence('we never love the money', seed=7);"
            "assert p['duration_s'] > 0;"
            "assert 'numpy' not in sys.modules, 'numpy in api process';"
            "assert 'ransom_note.render' not in sys.modules;"
            "assert 'ransom_note.say' not in sys.modules;"
            "print('clean')"
        ) % (str(ROOT), str(ROOT / "web"))
        out = subprocess.run([sys.executable, "-c", code],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-1000:])
        self.assertIn("clean", out.stdout)


class TestTenantAdapter(unittest.TestCase):
    def test_prefix_strip_and_tenant_env(self):
        import tenant
        handler = tenant.Handler.__new__(tenant.Handler)
        handler.path = "/ransom/health?env=preview"
        handler._strip_prefix()
        self.assertEqual(handler.path, "/health?env=preview")
        handler.path = "/ransom"
        handler._strip_prefix()
        self.assertEqual(handler.path, "/")
        handler.path = "/health"
        handler._strip_prefix()
        self.assertEqual(handler.path, "/health")

    def test_dynamic_config_from_environ(self):
        old = dict(os.environ)
        try:
            os.environ["RANSOM_ROOT"] = "/tmp/ransom-data"
            os.environ["RANSOM_CODE_ROOT"] = "/tmp/ransom-code"
            os.environ["RANSOM_TENANT"] = "1"
            os.environ["CASU_ENV"] = "preview"
            self.assertEqual(server.root(), Path("/tmp/ransom-data"))
            self.assertEqual(server.web_dir(),
                             Path("/tmp/ransom-code/web"))
            self.assertTrue(server.tenant_mode())
            self.assertEqual(server.switch_mode(), "preview")
            self.assertIsNone(server.preview_asset("/"))
        finally:
            os.environ.clear()
            os.environ.update(old)


if __name__ == "__main__":
    unittest.main()
