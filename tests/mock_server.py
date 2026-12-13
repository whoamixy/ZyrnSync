"""Contract-faithful stand-in for app/web/api.py (stdlib only) used by the browser checks.

Response shapes and validation rules are the ones in api.py / users.py (the contract tests keep them in
sync): pydantic-style 422s, 401 on bad tokens, 403 for locked quality, `{action, days}` user actions.
"""
from __future__ import annotations

import json
import mimetypes
import pathlib
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STATIC = pathlib.Path(__file__).resolve().parent.parent / "app" / "web" / "static"
ADMIN_TOKEN = "s3cret"
RANK = {"low": 0, "high": 1, "lossless": 2, "hifi": 3}
LITS = {"quality": set(RANK), "delivery": {"telegram", "links"}, "lang": {"en", "ru", "es", "de", "pt", "fr", "tr", "uk"},
        "caption_style": {"none", "default", "detailed", "simple", "custom"}, "results_view": {"buttons", "list"}}
BOOLS = {"zip_bundle", "spectrogram", "preview_card", "captions"}
PROV = [("jamendo", "Jamendo", "licensed", "available", "lossless"), ("audius", "Audius", "licensed", "available", "high"),
        ("internet_archive", "Internet Archive", "licensed", "available", "high"), ("library", "Library", "licensed", "needs_config", "lossless"),
        ("spotify", "Spotify", "metadata", "metadata_only", "high")]


class State:
    def __init__(self, name="Alex"):
        self.lock = threading.Lock()
        self.name, self.premium, self.used = name, False, 3
        self.s = {"quality": "high", "delivery": "telegram", "zip_bundle": False, "spectrogram": False, "preview_card": True,
                  "caption_style": "default", "caption_custom": "", "results_view": "buttons", "lang": "en"}
        self.prefs: dict = {}
        self.log: list[tuple[str, str, object]] = []  # (method, path, body) for assertions
        self.users = [{"id": 1000 + i, "username": f"user{i}" if i % 3 else None, "name": f"User{i}", "banned": False, "premium": False,
                       "premium_until": None, "created_at": "2026-11-01T10:00:00", "last_seen": "2026-12-12T10:00:00",
                       "used_today": i % 5, "quality": "high"} for i in range(40)]
        self.broadcasts: list[dict] = []
        self.public = {"operator": "Acme Audio Ltd", "dmca_email": "dmca@acme.example", "privacy_email": "privacy@acme.example",
                       "commercial_mode": True, "brand": "ZyrnSync", "bot_username": "zyrnsync_bot", "support_email": "help@acme.example",
                       "support_telegram": "acme_support"}

    def me(self):
        lim = {"free": {"daily": 10, "batch": 5}, "premium": {"daily": 500, "batch": 50}}
        l = lim["premium" if self.premium else "free"]
        q = self.s["quality"] if self.premium or RANK[self.s["quality"]] <= 1 else "high"
        return {"user": {"id": 42, "name": self.name, "username": "alex"},
                "plan": {"premium": self.premium, "premium_until": "2027-01-31T00:00:00Z" if self.premium else None, "daily_limit": l["daily"],
                         "used_today": self.used, "remaining_today": l["daily"] - self.used, "batch_cap": l["batch"]},
                "settings": {**self.s, "quality": q, "captions": self.s["caption_style"] != "none"},
                "presets": [{"key": k, "label": lb, "sub": sb, "locked": not self.premium and RANK[k] > 1}
                            for k, lb, sb in (("low", "Low", "MP3 128"), ("high", "High", "MP3 320"), ("lossless", "Lossless", "FLAC 16"), ("hifi", "Hi-Fi", "FLAC 24"))],
                "providers": [{"name": n, "display_name": d, "kind": k, "state": st, "note": "note for " + d, "max_quality": mq,
                               "enabled": self.prefs.get(n, {}).get("enabled", True), "priority": self.prefs.get(n, {}).get("priority", 50 + i)}
                              for i, (n, d, k, st, mq) in enumerate(PROV)],
                "commercial_mode": True, "limits": lim, "prices": {"currency": "XTR", "30": 250, "90": 600}}


def run(state: State, port: int = 0):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): ...

        def _send(self, code, obj=None, raw=None, ctype="application/json"):
            body = raw if raw is not None else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _err(self, code, detail):
            self._send(code, {"detail": detail})

        def _422(self, *fields):
            self._err(422, [{"loc": ["body", f], "msg": "invalid value", "type": "value_error"} for f in fields])

        def _admin_ok(self):
            if self.headers.get("X-Admin-Token") != ADMIN_TOKEN:
                self._err(401, "invalid admin token")
                return False
            return True

        def do_GET(self):
            u = urlparse(self.path)
            p = u.path
            state.log.append(("GET", self.path, None))
            if p == "/api/health":
                return self._send(200, {"ok": True})
            if p == "/api/public-config":
                return self._send(200, state.public)
            if p == "/api/me":
                if not (self.headers.get("Authorization") or "").lower().startswith("tma "):
                    return self._err(401, "Telegram authentication failed: missing initData")
                return self._send(200, state.me())
            if p.startswith("/api/admin/"):
                if not self._admin_ok():
                    return
                if p == "/api/admin/stats":
                    return self._send(200, {"total_users": len(state.users), "new_24h": 3, "active_24h": 9, "premium_users": sum(x["premium"] for x in state.users),
                                            "banned_users": sum(x["banned"] for x in state.users), "cached_files": 12, "active_jobs": 0, "queue_length": 0})
                if p == "/api/admin/users":
                    q = parse_qs(u.query)
                    lim, off = int(q.get("limit", ["25"])[0]), int(q.get("offset", ["0"])[0])
                    if not 1 <= lim <= 100 or off < 0:
                        return self._err(422, "bad paging")
                    s = q.get("q", [""])[0].strip().lstrip("@")
                    rows = [x for x in state.users if not s or (str(x["id"]) == s if s.isdigit() else s.lower() in (x["username"] or "").lower())]
                    return self._send(200, {"users": rows[off:off + lim]})
                if p == "/api/admin/broadcast":
                    return self._send(200, {"broadcasts": list(reversed(state.broadcasts))[:10]})
                return self._err(404, "not found")
            # static
            if p in ("/", ""):
                self.send_response(302); self.send_header("Location", "/app/"); self.end_headers(); return
            if p in ("/admin", "/admin/"):
                return self._send(200, raw=(STATIC / "admin" / "index.html").read_bytes(), ctype="text/html; charset=utf-8")
            if p.startswith("/app"):
                rel = p[len("/app"):].lstrip("/") or "index.html"
                f = STATIC / "app" / rel
                if f.is_file() and STATIC in f.resolve().parents:
                    return self._send(200, raw=f.read_bytes(), ctype=mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            self._err(404, "not found")

        def do_POST(self):
            p = urlparse(self.path).path
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._err(422, "bad json")
            state.log.append(("POST", p, body))
            if p in ("/api/settings", "/api/premium/invoice"):
                if not (self.headers.get("Authorization") or "").lower().startswith("tma "):
                    return self._err(401, "Telegram authentication failed: missing initData")
            if p == "/api/settings":
                bad = [k for k, ok in LITS.items() if k in body and body[k] not in ok]
                bad += [k for k in BOOLS if k in body and not isinstance(body[k], bool)]
                if "caption_custom" in body and (not isinstance(body["caption_custom"], str) or len(body["caption_custom"]) > 400):
                    bad.append("caption_custom")
                if "provider_prefs" in body and not isinstance(body["provider_prefs"], dict):
                    bad.append("provider_prefs")
                if bad:
                    return self._422(*bad)
                if "quality" in body and not state.premium and RANK[body["quality"]] > 1:
                    return self._err(403, f"{body['quality'].title()} requires Premium")
                with state.lock:
                    for k, v in body.items():
                        if k == "provider_prefs":
                            state.prefs = v
                        elif k in state.s:
                            state.s[k] = v
                        elif k == "captions":
                            state.s["caption_style"] = "default" if v else "none"
                return self._send(200, state.me())
            if p == "/api/premium/invoice":
                if body.get("days", 30) not in (30, 90):
                    return self._422("days")
                return self._send(200, {"link": "https://t.me/$mock-invoice"})
            if p.startswith("/api/admin/"):
                if not self._admin_ok():
                    return
                m = re.fullmatch(r"/api/admin/users/(\d+)", p)
                if m:
                    ok_a = {"ban", "unban", "grant_premium", "revoke_premium"}
                    days = body.get("days", 30)
                    if body.get("action") not in ok_a:
                        return self._422("action")
                    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
                        return self._422("days")
                    x = next((r for r in state.users if r["id"] == int(m.group(1))), None)
                    if not x:
                        return self._err(404, "user not found")
                    a = body["action"]
                    if a in ("ban", "unban"):
                        x["banned"] = a == "ban"
                    elif a == "grant_premium":
                        x["premium"], x["premium_until"] = True, (datetime.utcnow() + timedelta(days=days)).isoformat(timespec="seconds")
                    else:
                        x["premium"], x["premium_until"] = False, None
                    return self._send(200, x)
                if p == "/api/admin/broadcast":
                    t = body.get("text")
                    if not isinstance(t, str) or not 1 <= len(t) <= 4000 or not isinstance(body.get("premium_only", False), bool):
                        return self._422("text")
                    b = {"id": len(state.broadcasts) + 1, "status": "done", "sent": 40, "failed": 0, "text": t[:80], "created_at": "2026-12-13T10:00:00"}
                    state.broadcasts.append(b)
                    return self._send(200, {"id": b["id"], "status": "running"})
            self._err(404, "not found")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
