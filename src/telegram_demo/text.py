"""Shared, loss-minimizing cleanup for collected message text."""
from __future__ import annotations

import unicodedata

# Also used by the incitement scorer, so collection and scoring agree on these.
INVISIBLE_CHARACTERS = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff\u00ad")


def clean_text(text: str) -> str:
    """Keep case and inner whitespace; remove invisibles and standardize NFC/LF."""
    text = str(text or "").translate(INVISIBLE_CHARACTERS)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text).strip()
