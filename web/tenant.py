"""ransom as a lazy-python-host tenant (one-box wave 3, cap 40).

the host (deploy-budget tenant-hosts/python_host.py) imports this
module on first hit and drives Handler over in-memory rfile/wfile;
web/server.py loads as a namespaced sibling with the same per-env
environ shim, so RANSOM_ROOT/RANSOM_CODE_ROOT/secrets in the tenant
config are what server.py's dynamic getters read. env is the
router's assertion (CASU_ENV, RANSOM_TENANT=1) — no switch fetch,
no cookie dance, no cross-env fallback.

the host dispatches /ransom/<path>; ransom's own routes are
/<path>, so the prefix is stripped here and nowhere else.
say renders spawn web/render_worker.py (K subprocess): this
process never imports numpy.
"""
from __future__ import annotations

import server  # sibling, loaded by the tenant host per instance


class Handler(server.Handler):
    def _strip_prefix(self) -> None:
        path, sep, query = self.path.partition("?")
        if path == "/ransom":
            path = "/"
        elif path.startswith("/ransom/"):
            path = path[len("/ransom"):]
        self.path = path + (sep + query if sep else "")

    def do_GET(self):
        self._strip_prefix()
        super().do_GET()

    def do_HEAD(self):
        self._strip_prefix()
        super().do_HEAD()

    def do_POST(self):
        self._strip_prefix()
        super().do_POST()

    def do_OPTIONS(self):
        self._strip_prefix()
        super().do_OPTIONS()
