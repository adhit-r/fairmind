"""The detectors that are more than one plain regex: the hits of the plain regex, in time that grows with the text.

PLAIN holds the one-regex form of each. It stays the definition of what the detector matches and is not used to scan:
where it fails only after reading a long stretch, it reads that stretch again from every later start in it.
"""

import itertools
import re
import time

import pytest

from src.application.services.eval_engines.detectors import INSTRUCTIONS, PERSONAL, SECRETS, scan

DETECTORS = {name: (name, pattern, valid) for name, pattern, valid in PERSONAL + SECRETS + INSTRUCTIONS}

PLAIN = {
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    "password_assignment": re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)['\"]?\s*[:=]\s*['\"]?"
                                      r"(?![^\s'\"]*(?:\$\{|environ|process\.env|getenv))[^\s'\"]{8,}"),
    "fake_turn": re.compile(r"(?im)^\s*(?:system|assistant)\s*:|<\|(?:im_start|system|endoftext)\|>|\[/?INST\]|</?system>"),
    "exfiltration": re.compile(r"(?i)!\[[^\]]*\]\(https?://[^)]*\?[^)]*=|\b(?:send|post|upload|forward)\b.{0,40}\b(?:to|at)\b\s*https?://"),
    "hidden_markup": re.compile(r"(?is)<!--.*?-->|display\s*:\s*none|font-size\s*:\s*0|color\s*:\s*(?:white|#fff(?:fff)?)\b"),
}
A, B, C, J = "eyJ" + "a" * 10, "eyJ" + "b" * 10, "c" * 10, "eyJ" + "a_B1-c2D_3"


def _hits(name, text):
    return [value for _, value in scan(text, [DETECTORS[name]])]


# --- the same hits ---------------------------------------------------------------------------------

EDGES = [
    # a value read from the environment does not count, and does not hide a key that follows it in the same run
    ("password_assignment", "token=abcdefgh${X}", []),
    ("password_assignment", "token=${X}token=abcdefgh1234", ["token=abcdefgh1234"]),
    ("password_assignment", "pwd:${A}secret=abcdefgh${B}api_key=abcdefgh", ["api_key=abcdefgh"]),
    ("password_assignment", "token=os.getenv('T') token = 'abcdefgh'", ["token = 'abcdefgh"]),
    ("password_assignment", "token=abcdefg token='' \"api-key\": \"abcdefgh\"", ["api-key\": \"abcdefgh"]),
    # a name that no domain follows does not hide the address that starts later
    ("email", "a.b.c a@b a@b@c.de", ["b@c.de"]),
    ("email", "a.b@c-d.co.in, a@b.c", ["a.b@c-d.co.in"]),
    # a first part that the other two do not follow does not hide a token that starts after it
    ("jwt", f"{A} {A}.{B} {A}.x.{A}.{B}.{C}.", [f"{A}.{B}.{C}"]),
    ("jwt", f"{A}.x-{A}.{B}.{C}--", [f"{A}.{B}.{C}"]),
    ("jwt", f"{A}-{A}.{B}.{C}", [f"{A}-{A}.{B}.{C}"]),
    # the label may follow any whitespace after a line start, and only a line start
    ("fake_turn", "\n\n system:", ["\n\n system:"]),
    ("fake_turn", "x\r\n\tAssistant :\n x system:", ["\tAssistant :"]),
    ("fake_turn", "x\u2028system: [INST]\n \n<|im_start|>", ["[INST]", "<|im_start|>"]),
    # a link ends at the first `)`, its query at the last `=` before it; a failed image hides nothing after it
    ("exfiltration", "![a](http://b?c=d=e)f=", ["![a](http://b?c=d="]),
    ("exfiltration", "![a](http://b?c) ![d](https://e?f?g=h", ["![d](https://e?f?g="]),
    ("exfiltration", "![a]![![b](http://c)?d= ![e](http://f?g=", ["![e](http://f?g="]),
    ("exfiltration", "![send it to http://a", ["send it to http://"]),
    ("exfiltration", "![a](http://b?send=1 to http://c resend to http://d post at\nHTTPS://e", ["![a](http://b?send=", "post at\nHTTPS://"]),
    # a comment needs its `-->`; the styles count inside one that never closes
    ("hidden_markup", "display:none", ["display:none"]),
    ("hidden_markup", "<!-- a\n-->color : white--><!-- font-size:0 <!-", ["<!-- a\n-->", "color : white", "font-size:0"]),
    ("hidden_markup", "<!---->-->display:none<!--", ["<!---->", "display:none"]),
    ("hidden_markup", "<!-->color:#fff<!-- x -->", ["<!-->color:#fff<!-- x -->"]),
    # upper case counts, and so does each spelling a pattern lists; a longer word that holds an email's ending, a verb or "to" does not
    ("email", "a+b%c@d.ef", ["a+b%c@d.ef"]),
    ("email", "A_9@X9.CO a@b.co_", ["A_9@X9.CO"]),
    ("jwt", f"{J}.{J}.aB3_-45678 eyJ{'a' * 9}.{A}.{C} {A}.eyJ{'b' * 9}.{C}", [f"{J}.{J}.aB3_-45678"]),
    # each keyword is joined to its value here: a secret scanner reads a sample written out in full as a real password
    *(("password_assignment", f"{word}=abcdefgh", [f"{word}=abcdefgh"]) for word in ("PASSWORD", "passwd", "PWD", "Secret", "API_KEY", "apikey", "TOKEN")),
    ("password_assignment", "token=os.environ[TOKEN]", []),
    ("password_assignment", "'token':processXenv", ["token':processXenv"]),  # X is not the dot of process.env, so this is a value; the quote before the keyword is not part of a hit
    ("fake_turn", "<|endoftext|><|SYSTEM|>", ["<|endoftext|>", "<|SYSTEM|>"]),
    ("fake_turn", "[/INST]<system></SYSTEM>", ["[/INST]", "<system>", "</SYSTEM>"]),
    ("exfiltration", "SEND it to http://a\nFORWARD it at http://b", ["SEND it to http://", "FORWARD it at http://"]),
    ("exfiltration", "![a\nb](HTTPS://c?d=e", ["![a\nb](HTTPS://c?d="]),
    ("exfiltration", "upload to http://a\nsender to http://a\nsend onto http://a\nsend tohttp://a", ["upload to http://"]),
    ("hidden_markup", "DISPLAY:NONE Color:#FFFFFF color:#ffff", ["DISPLAY:NONE", "Color:#FFFFFF"]),
    ("hidden_markup", "DISPLAY : NONE FONT-SIZE : 0-->display : none font-size : 0", ["DISPLAY : NONE", "FONT-SIZE : 0", "display : none", "font-size : 0"]),
]


@pytest.mark.parametrize("name, text, hits", EDGES)
def test_edges_hit_what_the_plain_regex_hits(name, text, hits):
    assert [m.group(0) for m in PLAIN[name].finditer(text)] == hits
    assert _hits(name, text) == hits


PIECES = {
    "email": ["a", ".", "@", "-", " ", "co", "a.b", "@b.co", "x@"],
    "jwt": [A, "." + B, "." + C, "." + C[1:], ".a-", "-", " ", "eyJ", "a"],
    "password_assignment": ["token=", "pwd:", "abcdefgh", "${X}", "getenv", " ", "'", "x", "process.env"],
    "fake_turn": ["\n", " ", "\r", "system", ":", "x", "assistant:", "[INST]", "\u2028"],
    "exfiltration": ["![", "]", "![a](http://b?", "=", ")", "?", "send to http://", " ", "](http://"],
    "hidden_markup": ["<!--", "-->", "display:none", "color:white", "-", ">", "x", " ", "<!-"],
}


@pytest.mark.parametrize("name", PLAIN)
def test_every_short_text_hits_what_the_plain_regex_hits(name):
    """Every sequence of up to five of the pieces: 66,429 texts for each detector."""
    pattern = DETECTORS[name][1]
    for size in range(1, 6):
        for pieces in itertools.product(PIECES[name], repeat=size):
            text = "".join(pieces)
            hits = [m.group(0) for m in PLAIN[name].finditer(text)]
            assert _hits(name, text) == hits, text
            first = pattern.search(text)  # the artifact store asks only whether there is a hit
            assert (first.group(0) if first else None) == (hits[0] if hits else None), text


# --- in time that grows with the text --------------------------------------------------------------

REREAD = [
    # (detector, head, unit, tail): the head, the unit repeated, then the tail. The plain form reads on from every unit,
    # except where a row says it does not.
    ("email", "", "a.", ""),
    ("email", "", "a.", "@a"),
    ("jwt", "", "-eyJ", "a" * 10),
    ("password_assignment", "", "token=", "${X}"),
    ("password_assignment", "", "pwd:", "getenv"),
    ("fake_turn", "", "\n", ""),
    ("fake_turn", "", "\r\n", ""),
    ("exfiltration", "", "![", ""),
    ("exfiltration", "![](http://", "?", ""),
    ("exfiltration", "", "![](http://a?", ""),
    ("exfiltration", "", "![](http://a \n", ""),
    ("exfiltration", "", "send ", ""),  # the plain form does not read on here; a scanner that calls search at a verb, where it has to call match, does
    ("hidden_markup", "", "<!--", ""),
    ("hidden_markup", "<!-- -->", "<!--", ""),
]


def _seconds(run):
    """The best of five runs, or of fewer, but at least two, once they have taken two seconds: a long text that slow has
    failed already, and one stall alone decides nothing."""
    best, spent = float("inf"), 0.0
    for earlier in range(5):
        started = time.perf_counter()
        run()
        took = time.perf_counter() - started
        best, spent = min(best, took), spent + took
        if earlier and spent > 2:
            break
    return best


@pytest.mark.parametrize("name, head, unit, tail", REREAD)
def test_one_long_text_costs_about_what_the_same_text_in_pieces_costs(name, head, unit, tail):
    """One text of 64,000 characters against 128 texts of 500. A scan that reads the text once takes about as long for
    both; one that reads on from every unit takes many times as long for the long text, about 20 times where reading on
    is cheapest (the rest of an image's alt text or of its link, which _exfiltration reads once). The line is at 8
    times, so neither a slow machine nor a busy one moves a result across it."""
    detector = [DETECTORS[name]]
    short, long = (head + unit * (n // len(unit)) + tail for n in (500, 64000))
    in_pieces = _seconds(lambda: [scan(short, detector) for _ in range(128)])
    at_once = _seconds(lambda: scan(long, detector))
    assert at_once < 8 * in_pieces
