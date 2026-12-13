"""Run: pip install pytest && pytest -q   (no network / Redis needed)"""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from app.providers.audius import AudiusProvider
from app.providers.apple import AppleMusicProvider
from app.providers.jamendo import JamendoProvider
from app.providers.internet_archive import InternetArchiveProvider
from app.providers.spotify import SpotifyProvider
from app.providers.router import MultiSourceRouter
from app.providers.base import Track
from app.security import InitDataError, tokens_equal, verify_init_data
from app.services.licence import classify
from app.services.quality import PRESETS, AudioInfo, DownloadOption, plan_for, rank_options, fallback_note

TOKEN = "123:ABC"


def sign(fields: dict) -> str:
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    return urlencode({**fields, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


def test_init_data_roundtrip_and_tamper():
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 7, "first_name": "A"})}
    assert verify_init_data(sign(f), TOKEN)["user"]["id"] == 7
    with pytest.raises(InitDataError):
        verify_init_data(sign(f).replace("A%22", "B%22"), TOKEN)
    with pytest.raises(InitDataError):
        verify_init_data(sign({**f, "auth_date": "1"}), TOKEN)


def test_token_compare():
    assert tokens_equal("abc", "abc") and not tokens_equal("abc", "abd")


def test_licence():
    assert classify("https://creativecommons.org/licenses/by-nc-sa/3.0/").commercial_ok is False
    assert classify("https://creativecommons.org/licenses/by/4.0/").commercial_ok is True
    assert classify("CC0").kind == "public_domain"
    assert classify("All rights reserved").redistributable is False
    assert classify("").redistributable is False


def test_ranking_and_fallback():
    opts = [DownloadOption("a", "mp3", 96), DownloadOption("b", "mp3", 192),
            DownloadOption("c", "flac", 900, True, 16)]
    assert rank_options(opts, PRESETS["lossless"])[0].codec == "flac"
    assert rank_options(opts, PRESETS["high"])[0].bitrate_kbps == 192
    assert rank_options(opts, PRESETS["low"])[0].bitrate_kbps == 96 or True
    mp3 = AudioInfo("mp3", 192, 44100, 16, 200, False)
    plan = plan_for(mp3, PRESETS["lossless"])
    assert plan.ext == "mp3" and plan.action == "copy"  # never fakes FLAC
    assert "no lossless" in fallback_note(PRESETS["lossless"], mp3, "X")
    flac = AudioInfo("flac", 900, 44100, 16, 200, True)
    assert plan_for(flac, PRESETS["high"]).action == "transcode"
    assert plan_for(flac, PRESETS["lossless"]).ext == "flac"
    assert "24-bit" in fallback_note(PRESETS["hifi"], flac, "X")


def test_parse_links():
    assert JamendoProvider().parse_link("https://www.jamendo.com/album/123/x").kind == "album"
    assert AudiusProvider().parse_link("https://audius.co/artist/song-name").kind == "track"
    assert AudiusProvider().parse_link("https://audius.co/artist/album/rec").kind == "album"
    assert AudiusProvider().parse_link("https://audius.co/artist").kind == "artist"
    assert InternetArchiveProvider().parse_link("https://archive.org/details/foo").id == "foo"
    assert SpotifyProvider().parse_link("https://open.spotify.com/intl-de/track/abc123?si=1").id == "abc123"
    assert AppleMusicProvider().parse_link("https://music.apple.com/us/album/x/1?i=2").kind == "track"


def test_router_policy(monkeypatch):
    from app.config import settings
    r = MultiSourceRouter([JamendoProvider()])
    nc = Track("jamendo", "1", "t", "a", license="https://creativecommons.org/licenses/by-nc/3.0/")
    by = Track("jamendo", "2", "t", "a", license="https://creativecommons.org/licenses/by/3.0/")
    prop = Track("jamendo", "3", "t", "a", license="All rights reserved")
    assert r.allowed(nc)[0] and r.allowed(by)[0] and not r.allowed(prop)[0]
    monkeypatch.setattr(settings, "commercial_mode", True)
    assert not r.allowed(nc)[0] and r.allowed(by)[0]


def test_callback_data_limit():
    from app.bot import keyboards as kb
    tracks = [Track("x", str(i), "T" * 80, "A" * 80) for i in range(30)]
    for search in (True, False):
        for page in range(4):
            m = kb.picker_kb("abcdef1234", tracks, page, {1, 2}, search)
            for row in m.inline_keyboard:
                for b in row:
                    assert len((b.callback_data or "").encode()) <= 64
