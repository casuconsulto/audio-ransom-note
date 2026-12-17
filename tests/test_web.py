"""web service tests: auth gate, session tokens, say/coverage payloads.

the say test runs against the real corpus db/blobs when present
(local dev + box), and skips cleanly where they aren't (ci without
the private corpus). auth tests are pure.
"""
import hashlib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web"))
os.environ["RANSOM_PASSCODE_HASH"] = hashlib.sha256(b"test-pass").hexdigest()
os.environ["RANSOM_GUEST_PASSCODE_HASH"] = hashlib.sha256(
    b"guest-pass").hexdigest()
import server  # noqa: E402


class TestAuth(unittest.TestCase):
    def test_passcode(self):
        self.assertTrue(server.passcode_ok("test-pass"))
        self.assertTrue(server.passcode_ok(" test-pass\n"))  # paste-hardened
        self.assertFalse(server.passcode_ok("wrong"))
        self.assertFalse(server.passcode_ok(""))

    def test_guest_passcode(self):
        self.assertTrue(server.passcode_ok("guest-pass"))
        self.assertTrue(server.passcode_ok(" guest-pass\n"))

    def test_session_roundtrip_and_expiry(self):
        tok = server.make_session(now=1_000_000)
        self.assertTrue(server.valid_session(tok, now=1_000_100))
        self.assertFalse(server.valid_session(
            tok, now=1_000_000 + server.SESSION_TTL + 1))
        self.assertFalse(server.valid_session(tok + "x", now=1_000_100))
        self.assertFalse(server.valid_session(None))
        self.assertFalse(server.valid_session("garbage"))


class TestEnvOverride(unittest.TestCase):
    def test_query_preview_sticks_via_cookie(self):
        mode, source, cookie = server.resolve_env(
            "env=preview", None, "ransom.casuconsulto.click")
        self.assertEqual((mode, source), ("preview", "query"))
        self.assertIn("casu-env-ransom=preview", cookie)

    def test_dev_aliases_mean_preview(self):
        # oz dec 13 2026: dev/development alias preview,
        # cookie stores canonical preview; pill wording is
        # development, identifiers stay preview.
        for spelling in ("preview", "dev", "development"):
            mode, source, cookie = server.resolve_env(
                f"env={spelling}", None, "ransom.casuconsulto.click")
            self.assertEqual((mode, source), ("preview", "query"))
            self.assertIn("casu-env-ransom=preview", cookie)
        html = (ROOT / "web" / "index.html").read_text()
        self.assertIn('id="previewPill">(under development)<', html)
        # oz dec 13 2026: pill fixed bottom-right, out of flow,
        # always visible regardless of scroll, no added scroll height
        pill = html[html.find(".pill{"):]
        pill = pill[:pill.find("}")]
        self.assertIn("position:fixed", pill)
        self.assertIn("right:12px", pill)
        self.assertIn("bottom:calc(12px + env(safe-area-inset-bottom))", pill)

    def test_cookie_wins_over_host(self):
        mode, source, cookie = server.resolve_env(
            "", "casu-env-ransom=preview", "ransom.casuconsulto.click")
        self.assertEqual((mode, source, cookie),
                         ("preview", "cookie", None))

    def test_clear_drops_cookie(self):
        mode, source, cookie = server.resolve_env(
            "env=clear", "casu-env-ransom=preview",
            "ransom.casuconsulto.click")
        self.assertEqual(mode, "prod")
        self.assertIn("Max-Age=0", cookie)

    def test_switch_is_default_under_override(self):
        # canonical follows budget switch; query/cookie still win
        self.assertEqual(server.resolve_env(
            "", None, "ransom.casuconsulto.click",
            switch="preview")[:2], ("preview", "switch"))
        self.assertEqual(server.resolve_env(
            "env=prod", None, "ransom.casuconsulto.click",
            switch="preview")[0], "prod")
        self.assertEqual(server.resolve_env(
            "", "casu-env-ransom=prod", "ransom.casuconsulto.click",
            switch="preview")[0], "prod")
        self.assertEqual(server.resolve_env(
            "env=clear", "casu-env-ransom=prod",
            "ransom.casuconsulto.click", switch="preview")[0], "preview")
        # preview host beats switch=prod
        self.assertEqual(server.resolve_env(
            "", None, "ransom.preview.casuconsulto.click",
            switch="prod")[0], "preview")

    def test_switch_mode_fail_open_and_cache(self):
        server._SWITCH_CACHE.update(mode="prod", at=0.0)
        def boom():
            raise OSError("budget down")
        self.assertEqual(server.switch_mode(now=1000.0, fetch=boom),
                         "prod")
        server._SWITCH_CACHE.update(mode="prod", at=0.0)
        self.assertEqual(server.switch_mode(
            now=2000.0, fetch=lambda: {"mode": "preview"}), "preview")
        # cached: fetch not consulted again within 30s
        self.assertEqual(server.switch_mode(now=2010.0, fetch=boom),
                         "preview")
        server._SWITCH_CACHE.update(mode="prod", at=0.0)

    def test_preview_host_and_invalid_ignored(self):
        self.assertEqual(server.resolve_env(
            "", None, "ransom.preview.casuconsulto.click")[0], "preview")
        self.assertEqual(server.resolve_env(
            "env=bogus", None, "ransom.casuconsulto.click")[0], "prod")


@unittest.skipUnless((ROOT / "ransom.db").exists()
                     and (ROOT / "blobs").exists(),
                     "corpus db/blobs not present")
class TestSayCoverage(unittest.TestCase):
    def test_say_skips_missing(self):
        # nonsense token, not a real word: 'refrigerator' was the fixture
        # until it entered the corpus dec 16 2026 and the test went stale
        payload = server.say_sentence(
            "the xyzzyplugh is full of money")
        self.assertIn("xyzzyplugh", payload["skipped"])
        self.assertTrue(payload["audio_url"].startswith("/renders/"))
        self.assertGreater(payload["duration_s"], 0)
        self.assertLess(payload["coverage_pct"], 100)

    def test_say_rejects_empty_and_unknown_engine(self):
        with self.assertRaises(ValueError):
            server.say_sentence("!!!")
        with self.assertRaises(ValueError):
            server.say_sentence("money", engine="nope")

    def test_coverage_shape(self):
        stats = server.coverage_payload()
        self.assertGreater(stats["unique_words"], 0)
        self.assertIn("coverage_pct", stats["core_probe"])
        self.assertIsInstance(stats["top_words"][0], list)


class TestLayoutGuards(unittest.TestCase):
    """oz dec 13: horizontal overflow at full desktop width."""

    def test_no_horizontal_overflow_css(self):
        html = (Path(__file__).parent.parent / "web" /
                "index.html").read_text()
        self.assertIn("overflow-x:clip", html)
        self.assertIn("width:min(640px,100%)", html)
        self.assertIn("overflow-wrap:anywhere", html)
        self.assertIn(".row>*{flex:1;min-width:0}", html)
        self.assertIn(".word .wtext{flex:1;min-width:0}", html)

    def test_pill_fixed_bottom_right_under_development(self):
        html = (Path(__file__).parent.parent / "web" /
                "index.html").read_text()
        self.assertIn("position:fixed;right:12px", html)
        self.assertIn("(under development)", html)


class TestShellRouting(unittest.TestCase):
    """canonical in preview mode serves preview build's shell."""

    def setUp(self):
        server._SHELL_CACHE.clear()

    def test_preview_mode_fetches_preview_shell(self):
        body = server.shell_bytes(
            "preview", fetch=lambda p: b"preview shell __RANSOM_SERVER_MODE__")
        self.assertEqual(body, b"preview shell preview")

    def test_prod_mode_local_shell_no_fetch(self):
        def boom(p):
            raise AssertionError("prod must not fetch preview shell")
        body = server.shell_bytes("prod", fetch=boom)
        self.assertIn(b"prod", body)
        self.assertNotIn(b"__RANSOM_SERVER_MODE__", body)

    def test_preview_fetch_failure_fail_open_local(self):
        def boom(p):
            raise OSError("preview instance down")
        body = server.shell_bytes("preview", fetch=boom)
        self.assertIn(b"preview", body)  # local shell, mode injected
        self.assertIn(b"(under development)", body)


if __name__ == "__main__":
    unittest.main()


class TestServiceToken(unittest.TestCase):
    def setUp(self):
        self._old = server.SERVICE_TOKEN
        server._SERVICE_HITS.clear()

    def tearDown(self):
        server.SERVICE_TOKEN = self._old
        server._SERVICE_HITS.clear()

    def test_disabled_when_unset(self):
        server.SERVICE_TOKEN = ""
        self.assertFalse(server.service_token_ok(""))
        self.assertFalse(server.service_token_ok("anything"))
        self.assertFalse(server.service_token_ok(None))

    def test_exact_match_only(self):
        server.SERVICE_TOKEN = "s3cret-token-value"
        self.assertTrue(server.service_token_ok("s3cret-token-value"))
        self.assertTrue(server.service_token_ok(" s3cret-token-value "))
        self.assertFalse(server.service_token_ok("s3cret-token-valuf"))
        self.assertFalse(server.service_token_ok("s3cret"))
        self.assertFalse(server.service_token_ok(None))

    def test_rate_limit_window(self):
        for i in range(server.SERVICE_RATE_LIMIT):
            self.assertTrue(server.service_rate_ok(now=1000.0 + i * 0.1))
        self.assertFalse(server.service_rate_ok(now=1005.0))
        # window slides: hits older than 60s stop counting
        self.assertTrue(server.service_rate_ok(now=1061.0))
