"""What Sterling must never save to long-term memory: passwords, PINs, card and bank numbers, keys, codes."""
from __future__ import annotations

import re

_WORDS = re.compile(r"\b(password|passcode|passwd|pin(?: number| code)?|security code|cvv|cvc|sort code|"
                    r"account number|iban|national insurance|ni number|api key|secret key|private key|"
                    r"seed phrase|recovery phrase|2fa|one[- ]time code|login code|verification code)\b", re.I)
# Any other code that opens something ("the alarm code is 7390"), but not an error code, a postcode or a course code.
_CODE = re.compile(r"(?<!error )(?<!status )(?<!exit )(?<!area )(?<!country )(?<!dialling )(?<!post )(?<!zip )(?<!course )(?<!product )(?<!discount )(?<!promo )(?<!voucher )"
                   r"\b(?:codes?|combination|combo)\b[^\d.;!?]{0,30}\d(?:[ -]?\d){2,}", re.I)
_CODE_AFTER = re.compile(r"\b\d(?:[ -]?\d){2,7}\b[^\d.;!?]{0,12}\b(?:door|gate|alarm|garage|safe|lock|entry|key ?safe)\b[^\d.;!?]{0,8}\b(?:code|combination)\b", re.I)
_YEAR = re.compile(r"\b(?:in|since|from|by|until|before|after) (?:19|20)\d\d$", re.I)   # "wrote code in 2019"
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
    if _WORDS.search(text) or _KEY.search(text) or _SORT_CODE.search(text) or _IBAN.search(text) or _NI.search(text) \
            or any(not _YEAR.search(m.group()) for m in _CODE.finditer(text)) or _CODE_AFTER.search(text):
        return True
    for m in re.finditer(r"\d(?:[ -]?\d){12,}", text):   # a card number, even with other numbers next to it
        groups = re.split(r"[ -]", m.group())
        for i in range(len(groups)):
            digits = ""
            for g in groups[i:]:
                digits += g
                if 13 <= len(digits) <= 19 and _luhn(digits):
                    return True
    return False
