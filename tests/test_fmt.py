import json

from app.bot import fmt
from app.config import settings


def test_caption_styles():
    kw = dict(title="Midnight Signal", artist="Nova Echo", album="City Static", duration=252,
              detail="FLAC · 24-bit/96 kHz", note="", licence="CC BY 4.0", source="Jamendo")
    assert fmt.caption(style="none", **kw) is None
    simple = fmt.caption(style="simple", **kw)
    assert simple.splitlines() == ["<b>Midnight Signal</b>", "Nova Echo"]
    d = fmt.caption(style="default", **kw).splitlines()
    assert d == ["<b>Midnight Signal</b>", "Nova Echo · City Static", "FLAC · 24-bit/96 kHz"]
    det = fmt.caption(style="detailed", **kw)
    assert "4:12" in det and "CC BY 4.0" in det and "Jamendo" in det
    assert not any(ord(c) > 0x2000 for c in det)  # no emoji inside captions


def test_caption_escapes_and_fits():
    c = fmt.caption(title="<script>alert(1)</script>", artist="A&B", album="", detail="MP3 · 320 kbps", style="default")
    assert "<script>" not in c and "&lt;script&gt;" in c and "A&amp;B" in c
    huge = fmt.caption(title="T" * 5000, artist="A" * 5000, album="X" * 5000, detail="d", note="n" * 5000, style="detailed")
    assert len(huge) <= 1024


def test_custom_template():
    out = fmt.caption(title="Song", artist="Me <3", album="", detail="MP3", style="custom",
                      custom="{title} — {artist}\n{album}\n{bogus} <b>x</b>\n{format}")
    lines = out.splitlines()
    assert lines[0] == "Song — Me &lt;3"
    assert "{bogus} &lt;b&gt;x&lt;/b&gt;" in lines          # unknown key kept literally, user HTML neutralised
    assert "" not in lines and "{album}" not in out          # empty lines dropped, known-but-empty key renders nothing
    # an empty custom template fails safe: the default caption is still sent
    assert fmt.caption(title="t", style="custom", custom="   ") == "<b>t</b>"


def test_results_list_is_compact():
    from app.providers.base import Track
    tr = [Track("jamendo", str(i), "A very long track title that would sprawl across a phone bubble " * 2,
                "An equally long artist name " * 3, duration=200 + i) for i in range(20)]
    txt = fmt.results_text("Results for a rather long search query that keeps going", tr, 1, 8)
    body = [ln for ln in txt.splitlines() if ln[:1].isdigit()]
    assert len(body) == 8 and body[0].startswith("9.")
    assert all(len(__import__("re").sub(r"<[^>]+>", "", ln)) <= 70 for ln in body)
    assert "2 / 3" in txt


def test_clip_duration_size_and_fit():
    assert fmt.clip("a  b\n c", 10) == "a b c" and fmt.clip("x" * 50, 10) == "x" * 9 + "…"
    assert fmt.fmt_duration(3725) == "1:02:05" and fmt.fmt_duration(65) == "1:05" and fmt.fmt_duration(0) == ""
    assert fmt.fmt_size(5 * 2**20) == "5.0 MB"
    lines = ["<b>aaaa</b>", "bbbb", "cccc"]
    assert fmt.fit_lines(lines, 17) == "<b>aaaa</b>\nbbbb"  # drops whole lines, never splits a tag


def test_friendly_errors():
    class ProviderError(Exception): ...
    class MediaError(Exception): ...
    assert "timed out" in fmt.friendly_error(TimeoutError())
    assert fmt.friendly_error(ProviderError("no downloadable file")) == "no downloadable file"
    assert "couldn't be read" in fmt.friendly_error(MediaError("ffmpeg: Invalid data at /tmp/x"))
    assert "unexpected" in fmt.friendly_error(KeyError("secret/path"))


def test_custom_emoji_is_opt_in():
    settings.custom_emoji_ids = ""
    assert fmt.ic("ok") == "✅"
    settings.custom_emoji_ids = json.dumps({"ok": '123"><b'})
    try:
        out = fmt.ic("ok")
        assert out.startswith('<tg-emoji emoji-id="123&quot;&gt;&lt;b">') and out.endswith("✅</tg-emoji>")
        assert fmt.ic("warn") == "⚠️"
    finally:
        settings.custom_emoji_ids = ""
    settings.custom_emoji_ids = "{not json"
    assert fmt.ic("ok") == "✅"
    settings.custom_emoji_ids = ""
