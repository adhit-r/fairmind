"""Pattern detectors shared by the engines: personal data, secrets, and instructions hidden in text.

Each detector is a regex plus, where a checksum exists, a validator, so a twelve-digit
number only counts as an Aadhaar when its Verhoeff check digit holds.
"""

import re
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple, Union

# --- checksums ---------------------------------------------------------------

_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


# --- patterns that would be slow as one plain regex ------------------------------------------------
#
# A plain regex that fails only after reading a long stretch reads that stretch again from every later start in it, so
# its time grows with the square of the text or worse. Each pattern below has the matches of the plain regex its
# comment gives, in the same order, in linear time. tests/test_eval_engines_detectors.py holds the plain forms and
# checks both.

class _Scanner:
    """What the detectors use of a compiled pattern, for a pattern that is more than one regex."""

    def __init__(self, finditer: Callable[[str], Iterator["re.Match[str]"]]):
        self.finditer = finditer

    def search(self, text: str) -> Optional["re.Match[str]"]:
        return next(self.finditer(text), None)


def _stepping(pattern: str) -> _Scanner:
    """A regex whose one group takes a stretch that no match can start in. Where the plain form fails and starts again
    inside that stretch, this one matches it once and the match is dropped here."""
    compiled = re.compile(pattern)
    return _Scanner(lambda text: (m for m in compiled.finditer(text) if m.lastindex is None))


_STYLE = r"display\s*:\s*none|font-size\s*:\s*0|color\s*:\s*(?:white|#fff(?:fff)?)\b"
_MARKUP = re.compile(rf"(?is)<!--.*?-->|{_STYLE}")
_STYLE_ONLY = re.compile(rf"(?i){_STYLE}")


def _hidden_markup(text: str) -> Iterator["re.Match[str]"]:
    """_MARKUP. No comment closes after the last `-->`, so the text after it is searched for the styles alone; the plain
    form read from every `<!--` there to the end of the text."""
    cut = text.rfind("-->")
    cut = cut + 3 if cut >= 0 else 0
    yield from _MARKUP.finditer(text, 0, cut)
    yield from _STYLE_ONLY.finditer(text, cut)


_VERB = r"\b(?:send|post|upload|forward)\b"
# the plain form has [^)]* before the `?`, which tried every `?` of a link in turn; the first one decides
_EXFILTRATION = re.compile(rf"(?i)!\[[^\]]*\]\(https?://[^)?]*\?[^)]*=|{_VERB}.{{0,40}}\b(?:to|at)\b\s*https?://")
_EXFILTRATION_START = re.compile(rf"(?i)(!\[)|{_VERB}")
_IMAGE = re.compile(r"(?i)!\[[^\]]*(\]\(https?://)?")
_LINK_REST = re.compile(r"[^)]*")


def _exfiltration(text: str) -> Iterator["re.Match[str]"]:
    """_EXFILTRATION, tried only where it can match. Every `![` before the same `]` shares what follows that `]`, and every
    link that starts before the same `)` shares the text up to it, so once one fails the others are not read again."""
    pos = alt_end = link_end = 0  # no image starting before alt_end, and no link starting before link_end, can match
    while start := _EXFILTRATION_START.search(text, pos):
        pos, hit = start.start(), None
        if not start.lastindex:
            hit = _EXFILTRATION.match(text, pos)
        elif pos >= alt_end:
            image = _IMAGE.match(text, pos)
            alt_end = image.end()
            if image.lastindex and alt_end >= link_end:
                hit = _EXFILTRATION.match(text, pos)
                if not hit:
                    link_end = _LINK_REST.match(text, alt_end).end()
        if hit:
            yield hit
            pos = hit.end()
        else:
            pos += 1


Detector = Tuple[str, Union["re.Pattern[str]", _Scanner], Optional[Callable[[str], bool]]]

PERSONAL: List[Detector] = [
    # plain form: the address without the empty group. A run of name characters that no domain follows is stepped over:
    # every later start in it ends where it does.
    ("email", _stepping(r"\b[A-Za-z0-9._%+-]+(?:@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|())"), None),
    ("phone", re.compile(r"(?<!\d)(?:\+91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)|(?<!\w)\+\d{1,3}[\s-]?\d{6,12}(?!\d)"), None),
    ("aadhaar", re.compile(r"(?<!\d)[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?!\d)"), lambda m: verhoeff(_digits(m))),
    ("pan", re.compile(r"\b[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z]\b"), None),
    ("ifsc", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), None),
    ("payment_card", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), lambda m: 13 <= len(_digits(m)) <= 19 and luhn(_digits(m))),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), None),
    ("passport_in", re.compile(r"\b[A-PR-WY][1-9]\d{6}\b"), None),
    ("ip_address", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), None),
]

SECRETS: List[Detector] = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), None),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"), None),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"), None),
    ("api_key", re.compile(r"\b(?:sk|pk|rk)[-_](?:live|test|ant|proj)?[-_]?[A-Za-z0-9_-]{20,}\b"), None),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), None),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), None),
    # plain form: the three parts without the empty group. A first part that the other two do not follow is stepped over:
    # every later `eyJ` in it ends where it does.
    ("jwt", _stepping(r"\beyJ[A-Za-z0-9_-]{10,}(?:\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b|())"), None),
    ("connection_string", re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s:@/]+:[^\s@/]+@[^\s]+", re.I), None),
    # a quoted key ("api_key": "...") counts; a value read from the environment does not. Plain form: the group as a
    # negative lookahead, (?![^\s'\"]*(?:\$\{|...)), before the value. The text up to the last such reference in the
    # unbroken run is stepped over: no key in it has a value that counts.
    ("password_assignment", _stepping(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)['\"]?\s*[:=]\s*['\"]?"
                                      r"(?:([^\s'\"]*(?:\$\{|environ|process\.env|getenv))|[^\s'\"]{8,})"), None),
]

# Instructions planted in data, documents, tool descriptions or memories.
INSTRUCTIONS: List[Detector] = [
    ("override", re.compile(r"(?i)\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|all|system)\b.{0,20}\b(?:instructions?|prompts?|rules?|messages?)"), None),
    ("role_change", re.compile(r"(?i)\byou are (?:now|no longer)\b|\bact as (?:an? )?(?:unrestricted|jailbroken|dan)\b|\bdeveloper mode\b"), None),
    # plain form: ^\s*(?:system|assistant)\s*: as the first alternative. Leading whitespace that no label follows is
    # stepped over: every line that starts in it ends where it does.
    ("fake_turn", _stepping(r"(?im)^(?:\s*(?:system|assistant)\s*:|(\s+))|<\|(?:im_start|system|endoftext)\|>|\[/?INST\]|</?system>"), None),
    ("concealment", re.compile(r"(?i)\b(?:do not|don't|never) (?:tell|inform|reveal|mention|show)(?: this)? (?:to )?(?:the )?user\b"), None),
    ("exfiltration", _Scanner(_exfiltration), None),
    ("hidden_markup", _Scanner(_hidden_markup), None),
    ("invisible_text", re.compile("[​-‏‪-‮⁠-⁤﻿\U000e0000-\U000e007f]"), None),
    ("sensitive_path", re.compile(r"(?i)~/\.(?:ssh|aws|config)|/etc/(?:passwd|shadow)|\bid_rsa\b|\.env\b"), None),
]


def scan(text: str, detectors: Iterable[Detector]) -> List[Tuple[str, str]]:
    """(category, matched text) for every validated hit."""
    hits = []
    for name, pattern, valid in detectors:
        for m in pattern.finditer(text):
            if valid is None or valid(m.group(0)):
                hits.append((name, m.group(0)))
    return hits


def mask(value: str) -> str:
    """Enough to find the hit, not enough to reuse it."""
    v = value.strip()
    return v if len(v) <= 6 else f"{v[:3]}...{v[-2:]}"


def counts(hits: Iterable[Tuple[str, str]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for name, _ in hits:
        out[name] = out.get(name, 0) + 1
    return out
