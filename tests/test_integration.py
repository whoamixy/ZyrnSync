"""Needs the real dependencies (pip install -r requirements.txt pytest); skipped otherwise."""
import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("pydantic")
pytest.importorskip("aiogram")


def test_settings_patch_validation():
    from pydantic import ValidationError

    from app.services.users import SettingsPatch

    assert SettingsPatch(caption_style="custom", caption_custom="{title}", results_view="list").results_view == "list"
    for bad in ({"caption_style": "fancy"}, {"results_view": "grid"}, {"caption_custom": "x" * 401}, {"lang": "ro"}):
        with pytest.raises(ValidationError):
            SettingsPatch(**bad)


def test_migration_adds_columns_to_a_legacy_database():
    from sqlalchemy import create_engine, inspect, text

    from app.db import migrate_sync

    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, captions BOOLEAN NOT NULL)"))
        c.execute(text("INSERT INTO users VALUES (1, 1), (2, 0)"))
        assert migrate_sync(c) == ["users.caption_style", "users.caption_custom", "users.results_view"]
        assert migrate_sync(c) == []  # idempotent
        rows = dict(c.execute(text("SELECT id, caption_style FROM users")).all())
        assert rows == {1: "default", 2: "none"}
        assert {"caption_style", "caption_custom", "results_view"} <= {x["name"] for x in inspect(c).get_columns("users")}


def test_list_view_keyboard_stays_within_telegram_limits():
    from app.bot import keyboards as kb
    from app.providers.base import Track

    tracks = [Track("jamendo", str(i), "T" * 80, "A" * 80, duration=100) for i in range(30)]
    for view in ("buttons", "list"):
        for search in (True, False):
            for page in range(4):
                m = kb.picker_kb("abcdef1234", tracks, page, {1, 2}, search, view)
                for row in m.inline_keyboard:
                    for b in row:
                        assert len((b.callback_data or "").encode()) <= 64 and len(b.text) <= 60
    assert max(len(r) for r in kb.picker_kb("k", tracks, 0, set(), True, "list").inline_keyboard) <= 4


def test_admin_action_and_settings_via_api(monkeypatch):
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.web import api

    monkeypatch.setattr(settings, "admin_token", "tok")
    c = TestClient(api.app)
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/public-config").json()["brand"] == settings.brand_name
    assert c.get("/api/admin/stats").status_code == 401
    # a bad payload is rejected by validation (422) before it ever touches the database
    r = c.post("/api/admin/users/1", json={"premium": True}, headers={"X-Admin-Token": "tok"})
    assert r.status_code == 422
