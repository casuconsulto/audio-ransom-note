"""ransom web service — the say driver behind oz's passcode.

one small stdlib http service, run on the cloudzy box behind caddy
(ransom.casuconsulto.click + ransom.preview.casuconsulto.click, same
service, two vhosts). it exists because say/render need ransom.db,
the blob store, and ffmpeg/rubberband — none of which fit in a
vercel function. see docs/web.md for the architecture note.

access model: all corpus material is private_only, so this is not a
public jukebox. the page shell + og image are public (link previews
work, nothing plays); every api that touches the corpus and every
rendered wav requires a session cookie minted by POST /api/auth
against the same passcode oz uses on his other properties
(sha256 hash in RANSOM_PASSCODE_HASH, value never in git/logs).

env:
  RANSOM_ROOT           project root holding ransom.db/blobs/renders/web
                        (default: parent of this file's directory)
  RANSOM_PASSCODE_HASH  sha256 hex of the passcode (required for auth)
  RANSOM_GUEST_PASSCODE_HASH
                        sha256 hex of a second, separately revocable
                        guest passcode (optional; oz dec 13 2026, one
                        he can give his child without sharing his own)
  RANSOM_PORT           listen port (default 8077, localhost via caddy)
  RANSOM_SERVICE_TOKEN  shared secret for server-to-server callers
                        (mu's /ransom command, dec 14 2026). sent as
                        X-Ransom-Service-Token or Authorization: Bearer.
                        unset = service auth disabled. browser session
                        auth is unchanged either way.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(os.environ.get(
    "RANSOM_ROOT", Path(__file__).resolve().parent.parent))
WEB = ROOT / "web"
PORT = int(os.environ.get("RANSOM_PORT", "8077"))
PASSCODE_HASH = os.environ.get("RANSOM_PASSCODE_HASH", "").strip().lower()
GUEST_PASSCODE_HASH = os.environ.get(
    "RANSOM_GUEST_PASSCODE_HASH", "").strip().lower()
GUEST2_PASSCODE_HASH = os.environ.get(
    "RANSOM_GUEST2_PASSCODE_HASH", "").strip().lower()
SERVICE_TOKEN = os.environ.get("RANSOM_SERVICE_TOKEN", "").strip()
SESSION_TTL = 30 * 24 * 3600
_SERVICE_HITS: list[float] = []  # service-token say timestamps, 60s window
SERVICE_RATE_LIMIT = 30  # renders/min across all service callers
_RENDER_LOCK = threading.Lock()  # 1gb box: one render at a time
# one say pipeline at a time, end to end (dec 18 2026 hang:
# concurrent says each loaded 482k candidates and queued behind
# the render lock, thrashing swap until caddy 502'd; health/root
# starved behind the GIL). queueing here is bounded by the
# service rate limit + bot timeout, and each say is now seconds.
_SAY_LOCK = threading.Lock()
# per-token candidate cache, invalidated by db mtime (corpus sync
# swaps ransom.db atomically). bounded; candidates are shared
# read-only (choose copies before scoring).
_CAND_CACHE: dict = {"mtime_ns": None, "by_token": {}}
_CAND_CACHE_LOCK = threading.Lock()
_CAND_CACHE_MAX = 512
_LOGIN_FAILS: dict[str, list[float]] = {}


def _session_secret() -> bytes:
    return (os.environ.get("RANSOM_SESSION_SECRET")
            or PASSCODE_HASH or "unset").encode()


def make_session(now: float | None = None) -> str:
    """signed expiry token: '<exp>.<hmac>' — stateless, 30 days."""
    exp = int(now or time.time()) + SESSION_TTL
    sig = hmac.new(_session_secret(), str(exp).encode(),
                   hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_session(token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    exp_s, sig = token.split(".", 1)
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(now or time.time()):
        return False
    want = hmac.new(_session_secret(), exp_s.encode(),
                    hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, want)


ENV_COOKIE = "casu-env-ransom"  # site-wide toggle contract (toggle.md)
SWITCH_URL = os.environ.get(
    "RANSOM_SWITCH_URL",
    "https://api.casuconsulto.click/budget/switch/ransom/mode")
_SWITCH_CACHE: dict = {"mode": "prod", "at": 0.0}
_SWITCH_LOCK = threading.Lock()


def switch_mode(now: float | None = None, fetch=None) -> str:
    """budget switch mode for ransom, cached 30s, fail-open prod.
    canonical serves preview when oz flips the switch (dec 13 2026);
    a budget outage must never take the page down with it."""
    now = time.time() if now is None else now
    with _SWITCH_LOCK:
        if now - _SWITCH_CACHE["at"] < 30:
            return _SWITCH_CACHE["mode"]
    mode = "prod"
    try:
        if fetch is None:
            import urllib.request
            with urllib.request.urlopen(SWITCH_URL, timeout=3) as r:
                data = json.loads(r.read())
        else:
            data = fetch()
        if data.get("mode") in ("preview", "prod"):
            mode = data["mode"]
    except Exception:
        mode = "prod"  # fail-open
    with _SWITCH_LOCK:
        _SWITCH_CACHE.update(mode=mode, at=now)
    return mode


PREVIEW_SHELL_URL = os.environ.get(
    "RANSOM_PREVIEW_SHELL_URL", "http://127.0.0.1:8086")
_SHELL_CACHE: dict = {}
_SHELL_LOCK = threading.Lock()


def preview_asset(path: str, now: float | None = None,
                  fetch=None) -> bytes | None:
    """preview instance's static asset, cached 30s, fail-open None.

    canonical is served by the prod instance; when the switch (or
    ?env=preview) puts it in preview mode the shell itself must be
    the preview build, not prod's file with a preview label — that
    gap shipped dec 13 2026 (oz caught canonical serving old shell
    while headers said preview). preview instance serves itself
    locally, never fetches (no loop)."""
    if PORT == 8086 and fetch is None:
        return None
    now = time.time() if now is None else now
    with _SHELL_LOCK:
        hit = _SHELL_CACHE.get(path)
        if hit and now - hit[0] < 30:
            return hit[1]
    try:
        if fetch is None:
            import urllib.request
            req = urllib.request.Request(
                PREVIEW_SHELL_URL + path,
                headers={"Host": "ransom.preview.casuconsulto.click"})
            with urllib.request.urlopen(req, timeout=3) as r:
                body = r.read()
        else:
            body = fetch(path)
        if not body:
            return None
    except Exception:
        return None  # fail-open to local shell
    with _SHELL_LOCK:
        _SHELL_CACHE[path] = (now, body)
    return body


def shell_bytes(mode: str, fetch=None) -> bytes:
    """shell html for resolved mode: preview build in preview mode."""
    body = None
    if mode == "preview":
        body = preview_asset("/", fetch=fetch)
    if body is None:
        body = (WEB / "index.html").read_bytes()
    return body.replace(b"__RANSOM_SERVER_MODE__", mode.encode())


def resolve_env(query: str, cookie_header: str | None,
                host: str | None,
                switch: str | None = None) -> tuple[str, str, str | None]:
    """prod/development resolution, toggle contract:
    ?env=preview|prod wins and sticks via cookie (30d,
    SameSite=Lax, js-readable); dev/development alias preview
    (oz dec 13 2026), normalized to canonical preview,
    ?env=clear drops the cookie back to the default. precedence
    query > cookie > preview hostname > budget switch > prod.
    returns (mode, source, set_cookie_or_none)."""
    q = (parse_qs(query).get("env") or [""])[0]
    if q in ("dev", "development"):
        q = "preview"
    host_mode = "preview" if ".preview." in (host or "") else None
    default = host_mode or (switch if switch in ("preview", "prod")
                            else "prod")
    default_src = "host" if host_mode else "switch"
    if q in ("preview", "prod"):
        cookie = (f"{ENV_COOKIE}={q}; Path=/; Max-Age={SESSION_TTL}; "
                  "SameSite=Lax")
        return q, "query", cookie
    if q == "clear":
        return default, "query", f"{ENV_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax"
    for part in (cookie_header or "").split(";"):
        part = part.strip()
        if part.startswith(ENV_COOKIE + "="):
            val = part.split("=", 1)[1]
            if val in ("dev", "development"):
                val = "preview"
            if val in ("preview", "prod"):
                return val, "cookie", None
    return default, default_src, None


def passcode_ok(passcode: str) -> bool:
    """oz's passcode, or the guest one if configured. either mints the
    same session; the guest hash is separate so it can be revoked
    (drop the env var) without rotating oz's passcode everywhere."""
    if not isinstance(passcode, str) or not passcode.strip():
        return False
    got = hashlib.sha256(passcode.strip().encode()).hexdigest()
    ok = False
    for want in (PASSCODE_HASH, GUEST_PASSCODE_HASH,
                 GUEST2_PASSCODE_HASH):
        if want:
            ok = hmac.compare_digest(got, want) or ok
    return ok


def service_token_ok(presented: str | None) -> bool:
    """constant-time check of a presented service token. disabled
    (always False) when RANSOM_SERVICE_TOKEN is unset, so deploying
    this code before provisioning the secret opens nothing."""
    if not SERVICE_TOKEN or not presented:
        return False
    return hmac.compare_digest(presented.strip(), SERVICE_TOKEN)


def service_rate_ok(now: float | None = None) -> bool:
    """sliding-window cap on service-token renders. the render lock
    already serializes work on the 1gb box; this bounds queueing."""
    now = time.time() if now is None else now
    _SERVICE_HITS[:] = [t for t in _SERVICE_HITS if now - t < 60]
    if len(_SERVICE_HITS) >= SERVICE_RATE_LIMIT:
        return False
    _SERVICE_HITS.append(now)
    return True


def _candidates_for(conn, tokens: list[str]) -> dict:
    """targeted candidate lookup with mtime-invalidated cache."""
    import sys
    sys.path.insert(0, str(ROOT))
    from ransom_note.say import load_candidates_for
    try:
        mtime_ns = (ROOT / "ransom.db").stat().st_mtime_ns
    except OSError:
        mtime_ns = None
    with _CAND_CACHE_LOCK:
        if _CAND_CACHE["mtime_ns"] != mtime_ns:
            _CAND_CACHE.update(mtime_ns=mtime_ns, by_token={})
        by_token = _CAND_CACHE["by_token"]
        missing = [t for t in dict.fromkeys(tokens) if t not in by_token]
    if missing:
        loaded = load_candidates_for(conn, missing)
        with _CAND_CACHE_LOCK:
            if _CAND_CACHE["mtime_ns"] == mtime_ns:
                if len(by_token) + len(missing) > _CAND_CACHE_MAX:
                    by_token.clear()
                for t in missing:
                    # store the alias-resolved list choose() expects:
                    # exact token, else apostrophe-bare form
                    by_token[t] = (loaded.get(t)
                                   or loaded.get(t.replace("'", "")))
    return {t: by_token.get(t) for t in dict.fromkeys(tokens)
            if by_token.get(t)}


def say_sentence(text: str, gap: float = 0.0, engine: str = "rubberband",
                 pitch: float = 0.0, pitch_vary: float = 0.0,
                 seed: int = 0, artist: str | None = None,
                 boundary_extend: bool = True, timing: str = "model",
                 speechiness: float = 1.0) -> dict:
    """run the say pipeline in-process; returns the api payload.

    missing words are silently skipped in the audio (oz's rule) and
    named in the payload. raises ValueError with a user-facing
    message on bad input / nothing sayable.
    """
    import sys
    sys.path.insert(0, str(ROOT))
    from ransom_note import db as dbmod
    from ransom_note import dsp
    from ransom_note.edl import ENGINES, resolve
    from ransom_note.render import render, store_edl
    from ransom_note.flags import flags_path_for, load_flags
    from ransom_note.say import build_edl, choose, parse_input

    if engine not in ENGINES:
        raise ValueError(f"unknown engine: {engine}")
    parsed = parse_input(text or "")  # WordParamError -> 400 upstream
    tokens = [p.token for p in parsed]
    if not tokens:
        raise ValueError("nothing to say: no words in input")
    if len(tokens) > 60:
        raise ValueError("too long: 60 words max per render")
    with _SAY_LOCK:
        return _say_locked(text, tokens, parsed, gap, engine, pitch,
                           pitch_vary, seed, artist, boundary_extend,
                           timing, speechiness, dbmod, dsp, resolve,
                           render, store_edl, flags_path_for, load_flags,
                           build_edl, choose)


def _say_locked(text, tokens, parsed, gap, engine, pitch, pitch_vary,
                seed, artist, boundary_extend, timing, speechiness,
                dbmod, dsp, resolve, render, store_edl, flags_path_for,
                load_flags, build_edl, choose) -> dict:
    conn = dbmod.connect(ROOT / "ransom.db")
    try:
        return _say_with_conn(
            conn, text, tokens, parsed, gap, engine, pitch, pitch_vary,
            seed, artist, boundary_extend, timing, speechiness, dsp,
            resolve, render, store_edl, flags_path_for, load_flags,
            build_edl, choose)
    finally:
        conn.close()


def _say_with_conn(conn, text, tokens, parsed, gap, engine, pitch,
                   pitch_vary, seed, artist, boundary_extend, timing,
                   speechiness, dsp, resolve, render, store_edl,
                   flags_path_for, load_flags, build_edl, choose) -> dict:
    choices = choose(tokens, _candidates_for(conn, tokens), seed=seed,
                     artist_bias=artist or None,
                     puncts=[p.punct for p in parsed],
                     params=[p.params for p in parsed],
                     flags=load_flags(flags_path_for(ROOT / "ransom.db")))
    words = [{
        "token": ch.token,
        "skipped": ch.candidate is None,
        "word_id": ch.candidate.word_id if ch.candidate else None,
        "artist": ch.candidate.artist if ch.candidate else None,
        "song": ch.candidate.song if ch.candidate else None,
        "confidence": (round(ch.candidate.confidence, 2)
                       if ch.candidate else None),
        "flagged_fallback": ch.flagged_fallback,
    } for ch in choices]
    said = sum(1 for ch in choices if ch.candidate)
    if not said:
        raise ValueError("corpus can't say any of that")
    edl = resolve(conn, build_edl(
        text, choices, gap_s=gap, engine=engine, pitch=pitch,
        pitch_vary=pitch_vary, seed=seed,
        boundary_extend=boundary_extend, timing=timing,
        speechiness=speechiness))
    out = ROOT / "renders" / f"{edl.hash()}.wav"
    report_path = out.with_suffix(".report.json")
    with _RENDER_LOCK:
        if not (out.exists() and report_path.exists()):
            out.parent.mkdir(parents=True, exist_ok=True)
            mix, report = render(edl, ROOT / "blobs")
            dsp.write_wav(out, mix, edl.sample_rate)
            report["edl_id"] = store_edl(conn, edl)
            report_path.write_text(json.dumps(report, indent=2))
        duration = json.loads(report_path.read_text())["duration_s"]
    return {
        "audio_url": f"/renders/{out.name}",
        "duration_s": duration,
        "coverage_pct": round(100.0 * said / len(choices)),
        "said": said,
        "total": len(choices),
        "skipped": [ch.token for ch in choices if ch.candidate is None],
        "words": words,
    }


def flag_word(word_id: str, verdict: str) -> dict:
    """record feedback on one word instance (oz dec 13 2026).

    persists to flags.db beside the resolved ransom.db — never into
    ransom.db itself, which corpus sync replaces vm -> box. raises
    ValueError on unknown verdict / word_id not in the corpus."""
    import sqlite3
    import sys
    sys.path.insert(0, str(ROOT))
    from ransom_note.flags import flags_path_for, record_flag
    conn = sqlite3.connect(ROOT / "ransom.db")
    try:
        row = conn.execute(
            "select w.lemma, a.name from word w"
            " join artist a on a.id = w.artist_id where w.id = ?",
            (word_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("unknown word_id")
    stored = record_flag(flags_path_for(ROOT / "ransom.db"),
                         word_id, verdict, source="web")
    return {"ok": True, "word_id": word_id, "verdict": verdict,
            "lemma": row[0], "artist": row[1],
            "flag_id": stored["id"]}


def coverage_payload() -> dict:
    import sys
    sys.path.insert(0, str(ROOT))
    from ransom_note import db as dbmod
    from ransom_note.coverage import coverage_stats
    stats = coverage_stats(dbmod.connect(ROOT / "ransom.db"))
    stats["top_words"] = [list(t) for t in stats["top_words"]]
    return stats


def corpus_payload() -> dict:
    """artists with their ingested songs (segment stage reached)."""
    import sqlite3
    conn = sqlite3.connect(ROOT / "ransom.db")
    try:
        rows = conn.execute(
            "select a.name, s.title from song s"
            " join artist a on a.id = s.artist_id"
            " where exists (select 1 from ingest_stage i"
            "  where i.song_external_id = s.external_id"
            "  and i.stage in ('segment', 'done'))"
            " order by lower(a.name), lower(s.title)").fetchall()
    finally:
        conn.close()
    artists: dict[str, list[str]] = {}
    for name, title in rows:
        songs = artists.setdefault(name, [])
        if title not in songs:
            songs.append(title)
    return {"artists": [{"name": n, "songs": s}
                         for n, s in artists.items()],
            "song_count": sum(len(s) for s in artists.values())}


class Handler(BaseHTTPRequestHandler):
    server_version = "ransom/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet; journald has enough
        pass

    # -- helpers -----------------------------------------------------
    def _env(self) -> tuple[str, str, str | None]:
        # no caching: caddy pools upstream connections, and this
        # handler instance serves every request on one connection —
        # a cached env leaks the first request's mode to the rest
        # (caught live dec 13: canonical answered preview/host).
        return resolve_env(urlparse(self.path).query,
                           self.headers.get("Cookie"),
                           self.headers.get("Host"),
                           switch=switch_mode())

    def _cors(self) -> dict:
        """the canonical page is a shell; content comes from
        api.casuconsulto.click/ransom (oz dec 13), so the ransom
        origins need credentialed cors. allowlist, never *."""
        origin = self.headers.get("Origin") or ""
        if origin in ("https://ransom.casuconsulto.click",
                      "https://ransom.preview.casuconsulto.click"):
            return {"Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Credentials": "true",
                    "Vary": "Origin"}
        return {}

    def do_OPTIONS(self):
        extra = {}  # _send adds the cors allow-origin itself
        extra.update({
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "86400"})
        self._send(204, b"", "text/plain", extra)

    def _send(self, code: int, body: bytes, ctype: str,
              extra: dict | None = None):
        mode, source, set_cookie = self._env()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Robots-Tag", "noindex")
        self.send_header("x-served-from", mode)
        self.send_header("x-env-source", source)
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        for k, v in self._cors().items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj: dict, extra: dict | None = None):
        self._send(code, json.dumps(obj).encode(),
                   "application/json", extra)

    def _service_authed(self) -> bool:
        presented = self.headers.get("X-Ransom-Service-Token")
        if not presented:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                presented = auth[7:]
        return service_token_ok(presented)

    def _authed(self) -> bool:
        # session, or service token (mu). /api/flag stays session-only
        # via _session_authed: the bot renders, it does not curate.
        if self._service_authed():
            return True
        return self._session_authed()

    def _session_authed(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            part = part.strip()
            if part.startswith("ransom-session="):
                return valid_session(part.split("=", 1)[1])
        return False

    def _body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    # -- routes ------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            # inject resolved mode so shell js api-base + pill follow
            # the budget switch without a second round trip
            mode = self._env()[0]
            return self._send(200, shell_bytes(mode),
                              "text/html; charset=utf-8",
                              {"Cache-Control": "no-cache"})
        if path.startswith("/assets/"):
            # vendored themes css + fonts (dec 16 2026 fonts
            # everywhere): static, public like the shell, css and
            # woff2 only, no traversal out of web/assets. preview
            # mode serves the preview instance's copy, same as the
            # shell/og, so canonical preview never mixes builds.
            rel = path[len("/assets/"):]
            if not re.fullmatch(r"[A-Za-z0-9_./-]+\.(css|woff2)",
                                rel) or ".." in rel.split("/"):
                return self._json(404, {"error": "not found"})
            ctype = ("text/css; charset=utf-8"
                     if rel.endswith(".css") else "font/woff2")
            cache = ("public, max-age=3600, must-revalidate"
                     if rel.endswith(".css")
                     else "public, max-age=86400")
            body = None
            if self._env()[0] == "preview":
                body = preview_asset(path)
            if body is None:
                f = WEB / "assets" / rel
                if not f.is_file():
                    return self._json(404, {"error": "not found"})
                body = f.read_bytes()
            return self._send(200, body, ctype,
                              {"Cache-Control": cache})
        if path == "/og-image.png":
            body = None
            if self._env()[0] == "preview":
                body = preview_asset("/og-image.png")
            return self._send(
                200, body or (WEB / "og-image.png").read_bytes(),
                "image/png")
        if path == "/health":
            return self._json(200, {"ok": True, "service": "ransom"})
        if path == "/.deploy-token":
            f = ROOT / ".deploy-token"
            if f.exists():
                return self._send(200, f.read_bytes(), "text/plain")
            return self._send(404, b"no token\n", "text/plain")
        if path == "/api/me":
            return self._json(200, {"authed": self._authed()})
        if path == "/api/coverage":
            if not self._authed():
                return self._json(401, {"error": "passcode required"})
            return self._json(200, coverage_payload())
        if path == "/api/corpus":
            if not self._authed():
                return self._json(401, {"error": "passcode required"})
            return self._json(200, corpus_payload())
        m = re.fullmatch(r"/renders/([0-9a-f]{16})\.wav", path)
        if m:
            if not self._authed():
                return self._json(401, {"error": "passcode required"})
            f = ROOT / "renders" / f"{m.group(1)}.wav"
            if not f.exists():
                return self._json(404, {"error": "no such render"})
            return self._send(200, f.read_bytes(), "audio/wav",
                              {"Cache-Control": "private, max-age=86400"})
        return self._json(404, {"error": "not found"})

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._body_json()
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "invalid json"})
        if path == "/api/auth":
            ip = self.client_address[0]
            now = time.time()
            fails = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 600]
            if len(fails) >= 10:
                return self._json(429, {"error": "too many tries, wait"})
            if not PASSCODE_HASH and not GUEST_PASSCODE_HASH:
                return self._json(503, {"error": "auth not configured"})
            if not passcode_ok(str(body.get("passcode") or "")):
                fails.append(now)
                _LOGIN_FAILS[ip] = fails
                return self._json(401, {"error": "wrong passcode"})
            cookie = (f"ransom-session={make_session()}; Path=/; "
                      f"Max-Age={SESSION_TTL}; HttpOnly; Secure; "
                      "SameSite=Lax")
            return self._json(200, {"ok": True},
                              {"Set-Cookie": cookie})
        if path == "/api/logout":
            return self._json(200, {"ok": True}, {"Set-Cookie":
                              "ransom-session=; Path=/; Max-Age=0; "
                              "HttpOnly; Secure; SameSite=Lax"})
        if path == "/api/say":
            if not self._authed():
                return self._json(401, {"error": "passcode required"})
            if self._service_authed() and not service_rate_ok():
                return self._json(429, {"error": "service rate limit"})
            try:
                payload = say_sentence(
                    text=str(body.get("text") or "")[:500],
                    gap=max(-0.05, min(1.0, float(body.get("gap") or 0))),
                    engine=str(body.get("engine") or "rubberband"),
                    pitch=max(-12.0, min(12.0,
                                         float(body.get("pitch") or 0))),
                    pitch_vary=max(0.0, min(6.0, float(
                        body.get("pitch_vary") or 0))),
                    seed=int(body.get("seed") or 0),
                    boundary_extend=body.get("boundary_extend") is not False,
                    timing=("constant" if body.get("timing") == "constant"
                            else "model"),
                    speechiness=max(0.0, min(2.0, float(
                        body.get("speechiness") if body.get("speechiness")
                        is not None else 1.0))),
                    artist=(str(body["artist"])[:64]
                            if body.get("artist") else None))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except Exception as exc:  # render crash -> json, not a dropped socket
                print(f"say failed: {exc!r}", flush=True)
                return self._json(500, {"error": "render failed"})
            return self._json(200, payload)
        if path == "/api/flag":
            if not self._session_authed():
                return self._json(401, {"error": "passcode required"})
            try:
                payload = flag_word(str(body.get("word_id") or ""),
                                    str(body.get("verdict") or "wrong"))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, payload)
        return self._json(404, {"error": "not found"})


def main() -> int:
    # say-path indexes on pre-existing dbs (dec 18 2026 hang);
    # seconds on the live corpus, once at startup. failure here
    # must not take the page down — say just stays slow.
    try:
        import sys
        sys.path.insert(0, str(ROOT))
        from ransom_note import db as dbmod
        conn = dbmod.connect(ROOT / "ransom.db")
        try:
            dbmod.ensure_say_indexes(conn)
        finally:
            conn.close()
    except Exception as exc:
        print(f"warning: say indexes not ensured: {exc!r}", flush=True)
    if not SERVICE_TOKEN:
        # dec 17-18 2026: driver env rewrite dropped the token and
        # mu's /ransom silently degraded to "passcode required".
        # loud in the journal from now on.
        print("warning: RANSOM_SERVICE_TOKEN unset — service auth "
              "(mu /ransom) disabled", flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"ransom web on 127.0.0.1:{PORT}, root {ROOT}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
