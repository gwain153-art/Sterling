"""What Sterling must never save to long-term memory: passwords, PINs, card and bank numbers, keys, codes."""
from __future__ import annotations

import re

_WORDS = re.compile(r"\b(password|passcode|passwd|pin(?: number| code)?|security code|cvv|cvc|sort code|"
                    r"account number|iban|national insurance|ni number|api key|secret key|private key|"
                    r"seed phrase|recovery phrase|2fa|one[- ]time code|login code|verification code)\b", re.I)
_KEY = re.compile(r"\b(sk-[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{20,})")
_SORT_CODE = re.compile(r"\b\d{2}-\d{2}-\d{2}\b")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_NI = re.compile(r"\b[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.I)


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n > 4 else n * 2
        total, alt = total + n, not alt
    return total % 10 == 0


def looks_secret(text: str) -> bool:
    """True if the text looks like it holds a secret that must not be stored."""
    if _WORDS.search(text) or _KEY.search(text) or _SORT_CODE.search(text) or _IBAN.search(text) or _NI.search(text):
        return True
    for m in re.finditer(r"(?:\d[ -]?){13,19}", text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False
