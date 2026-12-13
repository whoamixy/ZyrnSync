"""Static UI <-> API contract checks (stdlib only). They read api.py / users.py with `ast` and compare
with what the Mini App and Admin JavaScript actually send and read, so drift fails loudly."""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent / "app"
API = (ROOT / "web/api.py").read_text("utf-8")
USERS = (ROOT / "services/users.py").read_text("utf-8")
APPJS = (ROOT / "web/static/app/app.js").read_text("utf-8")
ADMIN = (ROOT / "web/static/admin/index.html").read_text("utf-8")


def cls_fields(src: str, name: str) -> dict[str, str]:
    for n in ast.parse(src).body:
        if isinstance(n, ast.ClassDef) and n.name == name:
            return {s.target.id: ast.get_source_segment(src, s.annotation) for s in n.body if isinstance(s, ast.AnnAssign)}
    raise AssertionError(name)


def literal_values(ann: str) -> list[str]:
    m = re.search(r"Literal\[(.*?)\]", ann)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def js_array(src: str, const: str) -> list[str]:
    m = re.search(const + r"\s*=\s*\[(.*?)\]", src, re.S)
    assert m, const
    return re.findall(r"'([^']+)'", m.group(1))


def test_required_routes_still_exist():
    for route in ('"/api/health"', '"/api/public-config"', '"/api/me"', '"/api/settings"', '"/api/premium/invoice"',
                  '"/api/admin/stats"', '"/api/admin/users"', '"/api/admin/users/{uid}"', '"/api/admin/broadcast"', '"/admin"'):
        assert route in API, route
    assert 'app.mount("/app"' in API and 'startswith("tma ")' in API
    assert "x_admin_token: str | None = Header" in (ROOT / "security.py").read_text("utf-8")  # => X-Admin-Token
    assert "'X-Admin-Token':A.token" in ADMIN and "'Authorization:'tma '" not in ADMIN and "Authorization:'tma '+" in APPJS


def test_admin_userction_payloads_match_backend():
    f = cls_fields(API, "UserAction")
    actions = literal_values(f["action"])
    assert set(actions) == {"ban", "unban", "grant_premium", "revoke_premium"}
    assert "days" in f and "ge=1" in API and "le=3650" in API
    sent = set(re.findall(r"act\('([a-z_]+)'", ADMIN))
    assert sent and sent <= set(actions), sent - set(actions)
    assert set(re.findall(r"const ACTIONS=\[(.*?)\]", ADMIN)[0].replace("'", "").split(",")) == set(actions)
    # the old, broken shape must be gone
    assert "{premium:" not in ADMIN.split("openUser")[1].split("/* ---------- broadcast")[0]


def test_broadcast_payload_matches_backend():
    f = cls_fields(API, "BroadcastReq")
    assert set(f) >= {"text", "premium_only"}
    assert "premium_only:prem" in ADMIN and "text:v" in ADMIN
    assert "max_length=4000" in API and "MAX=4000" in ADMIN


def test_settings_keys_and_literals_match_backend():
    f = cls_fields(USERS, "SettingsPatch")
    # `captions` (bool) is the legacy field the server still accepts; the app sends caption_style instead
    assert set(js_array(APPJS, "const SETTING_KEYS")) == set(f) - {"captions"}, set(js_array(APPJS, "const SETTING_KEYS")) ^ set(f)
    assert set(literal_values(f["quality"])) == {"low", "high", "lossless", "hifi"}
    assert set(literal_values(f["delivery"])) == {"telegram", "links"}
    assert set(literal_values(f["caption_style"])) == {c for c in re.findall(r"\['([a-z]+)','[A-Z]", APPJS.split("const CAPS=")[1].split("const CKEYS")[0])}
    assert set(literal_values(f["results_view"])) == {"buttons", "list"}
    assert set(literal_values(f["lang"])) == set(re.findall(r"\['([a-z]{2})','[^']+'\]", APPJS.split("const LANGS=")[1].split("\n")[0]))
    assert "max_length=400" in USERS and 'maxlength="400"' in APPJS


def test_me_payload_exposes_everything_the_app_reads():
    body = API.split("def me_payload")[1].split("\n@app")[0]
    for key in ("user", "plan", "settings", "presets", "providers", "commercial_mode", "limits", "prices",
                "caption_style", "caption_custom", "results_view", "captions"):
        assert f'"{key}"' in body, key
    plan = USERS.split("def plan_payload")[1].split("\ndef ")[0]
    for k in ("premium", "premium_until", "daily_limit", "used_today", "batch_cap"):
        assert f'"{k}"' in plan, k
    for k in ("pl.premium", "pl.used_today", "pl.daily_limit", "pl.premium_until"):
        assert k in APPJS, k


def test_invoice_days_and_public_config_contract():
    assert "days: Literal[30, 90]" in API.replace("  ", " ") or "Literal[30, 90]" in API
    assert "JSON.stringify({days})" in APPJS
    for k in ("operator", "dmca_email", "privacy_email", "commercial_mode"):
        assert f'"{k}"' in API.split("def public_config")[1].split("\n@app")[0], k


def test_no_stale_branding_or_unsafe_viewport():
    for name in ("app/index.html", "app/legal.html", "admin/index.html"):
        html = (ROOT / "web/static" / name).read_text("utf-8")
        assert "[YOUR_NAME]" not in html and "Zynex" not in html
        assert "user-scalable=no" not in html and "maximum-scale" not in html
    assert "[YOUR_NAME]" not in APPJS and "ZyrnSync" in APPJS
    assert "innerHTML" in APPJS and "const esc=" in APPJS and "const {esc,Cfg}=window.TMA" in ADMIN
