"""Licence classifier: Public Domain / Creative Commons / proprietary / unknown."""
from __future__ import annotations

import re
from dataclasses import dataclass

_CC_URL = re.compile(r"licenses/(by(?:-nc)?(?:-sa|-nd)?)/(\d\.\d)")
_CC_TXT = re.compile(r"\bcc[\s_-]*(by(?:[\s_-]*nc)?(?:[\s_-]*(?:sa|nd))?)\b", re.I)


@dataclass(frozen=True)
class Licence:
    kind: str  # public_domain | cc | proprietary | unknown
    label: str
    commercial_ok: bool
    redistributable: bool  # may the bot deliver a copy to users?
    no_derivatives: bool = False  # ND: deliver unmodified audio (no transcoding)


def classify(text: str | None) -> Licence:
    t = (text or "").strip().lower()
    if not t:
        return Licence("unknown", "Licence unknown", False, False)
    if any(x in t for x in ("publicdomain", "public domain", "cc0", "/zero/", "pdm", "no known copyright")):
        return Licence("public_domain", "Public Domain / CC0", True, True)
    code = None
    if m := _CC_URL.search(t):
        code = m.group(1)
    elif m := _CC_TXT.search(t):
        code = re.sub(r"[\s_]+", "-", m.group(1).lower())
    elif "attribution" in t or "creative commons" in t:
        code = "by"
        if "noncommercial" in t or "non-commercial" in t:
            code += "-nc"
        if "sharealike" in t:
            code += "-sa"
        if "noderiv" in t:
            code += "-nd"
    if code:
        parts = code.split("-")
        return Licence("cc", "CC " + code.upper(), "nc" not in parts, True, "nd" in parts)
    if "all rights reserved" in t or "©" in t or "copyright" in t:
        return Licence("proprietary", "All rights reserved", False, False)
    return Licence("unknown", "Licence unknown", False, False)
