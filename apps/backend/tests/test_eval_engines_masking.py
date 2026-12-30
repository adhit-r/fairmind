"""Masking every hit of a text: the text a pass per hit gives, in time that grows with the text.

`plain` is the pass per hit. It stays the definition of the masked text. It is not what runs on a text with many hits,
because it reads the whole text once for every one of them.
"""

import random
import re
import time

import pytest

from src.application.services.eval_engines import behaviour, data, masking, ops
from src.application.services.eval_engines.detectors import PERSONAL, SECRETS, mask, scan

FAKE_AWS = "AKIA" + "IOSFODNN7EXAMPLE"


def plain(text, detectors):
    for _, value in scan(text, detectors):
        text = text.replace(value, mask(value))
    return text


@pytest.fixture(params=[(8, 10**9), (2, 10**9), (8, 12), (8, 0)],
                ids=["marks of 8", "marks of 2", "gives up on some", "gives up at once"])
def in_pieces(request, monkeypatch):
    """Every text takes the path that a text with many hits takes. With 12 steps a hit, about half of the generated
    texts run out of steps part-way and get the pass per hit; with none, every text does at its first step."""
    marks, steps = request.param
    monkeypatch.setattr(masking, "FEW", 0)
    monkeypatch.setattr(masking, "GRAM", marks)
    monkeypatch.setattr(masking, "SLACK", steps)


# --- the same text ---------------------------------------------------------------------------------

def _made_up(*patterns):
    return [(f"made up {n}", re.compile(pattern), None) for n, pattern in enumerate(patterns)]


EDGES = [
    # a hit inside a later hit is masked first, and the later hit is then no longer there
    (f"token={FAKE_AWS} and {FAKE_AWS}", SECRETS, "token=AKI...LE and AKI...LE"),
    # a hit inside an earlier hit goes with it, and is masked where it stands alone
    ("postgres://user:pass@host.example.com/db then pass@host.example.com", SECRETS + PERSONAL, "pos...db then pas...om"),
    # the same hit many times
    (" ".join(["bob@example.com"] * 5), PERSONAL, " ".join(["bob...om"] * 5)),
    # an address that overlaps itself: the end of its mask and what follows make the address again, for its second turn
    ("1.1.1.1.1.1.1 and 1.1.1.1", PERSONAL, "1.1....1.1....1 and 1.1....1"),
    # a hit is masked wherever its text stands, also where the detector did not find it
    ("write to bob@example.com. Then bob@example.com.pany", SECRETS + PERSONAL, "write to bob...om. Then bob...om.pany"),
    # a hit that already reads like a mask
    ("token=abc...yzabc...yz token=abc...yz", SECRETS, "tok...yz tok...yz"),
    # a card number that ends in a space loses the space, and a later hit then lies across the join
    ("host 1.2.3.4, card 4111 1111 1111 1111 .2.3.4", PERSONAL, "host 1.2....4, card 411...11.2....4"),
    # the same, where the hit that then lies across the join is found by characters after the mask
    ("ip 1.22.3.4, host 1.2.3.4, card 4111 1111 1111 1111 .2.3.4", PERSONAL, "ip 1.2....4, host 1.2....4, card 411...11.2....4"),
    # a value that starts with a space loses it, and a later hit then ends in the first character of the mask
    ("bbbbbba, bbbbbb abababa", _made_up(r" [ab]{7}", r"b{6}a"), "bbb...ba, bbb...baba...ba"),
    # the same, where no other value reaches as far back from its mark as that later hit
    ("bbbbbbba, bbbbbbb ababab", _made_up(r" [ab]{6}", r"b{7}a"), "bbb...ba,bbb...bababab"),
    # a hit that an earlier mask removed, and a later mask makes again in time for its next turn
    ("bbbbbba,cbbbbbbacbbbbbb abababa,bbbbbba", _made_up(r"cb{6}ac", r"b{6}a| [ab]{7}"), "bbb...ba,cbb...acbbb...baba...ba,bbb...ba"),
    # the characters a hit is looked for by also stand two places before it, where there is no hit
    ("aaaaaaaaaaab", _made_up(r"a{9}b"), "aaaaa...ab"),
    # a mask that makes a second value twice, which is then masked once
    ("......a .......", _made_up(r"[ab.]{7,10}", r"\.{7,12}"), ".........a ........."),
]


@pytest.mark.parametrize("text, detectors, shown", EDGES)
def test_a_text_with_few_hits_is_masked_by_a_pass_per_hit(text, detectors, shown):
    assert masking.masked(text, detectors) == plain(text, detectors) == shown


@pytest.mark.parametrize("text, detectors, shown", EDGES)
def test_a_text_with_many_hits_is_masked_to_the_same_text(in_pieces, text, detectors, shown):
    assert masking.masked(text, detectors) == shown


TOYS = [r"[ab.]{7,10}", r"a[ab]{6}", r"\.+[ab]{5,9}", r"[ab]{5,9}\.+", r"(?:[ab] ?){7,9}", r"b[ab. ]{6,12}b",
        r"[ab]{2}\.{3}[ab]{2,6}", r" ?[ab]{7,8} ?", r"\.{7,12}", r"\s[ab.]{6,9}\s", r"(?:ab|ba){4,6}"]


def test_generated_texts_are_masked_as_a_pass_per_hit_masks_them(in_pieces):
    """Made-up detectors over three or four characters, so that hits overlap, sit inside each other, start and end in
    full stops and spaces, and come back once a mask is in place."""
    rng = random.Random(20261230)
    for _ in range(3000):
        detectors = [(f"toy{i}", re.compile(p), None) for i, p in enumerate(rng.sample(TOYS, rng.randint(1, 4)))]
        alphabet = rng.choice(["ab.", "ab. ", "a. ", "ab", "ab.\n "])
        text = "".join(rng.choice(alphabet) for _ in range(rng.choice([10, 20, 40, 80, 200])))
        assert masking.masked(text, detectors) == plain(text, detectors), (text, [d[1].pattern for d in detectors])


# --- in time that grows with the text --------------------------------------------------------------


def _seconds(run):
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        run()
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("show", [lambda text: ops._scrub(text, 10**9), behaviour._masked, data._cell],
                         ids=["ops._scrub", "behaviour._masked", "data._cell"])
def test_one_long_text_costs_about_what_the_same_text_in_pieces_costs(show):
    """12,800 keys in one text against the same keys in 32 texts of 400. Masking that reads a text once takes about as
    long for both; a pass per hit takes about 16 times as long for the one text. The line is at 8 times, so neither a
    slow machine nor a busy one moves a result across it."""
    keys = [f"token=v{i:07d}" for i in range(12800)]
    pieces = [" ".join(keys[i:i + 400]) for i in range(0, len(keys), 400)]
    whole = " ".join(keys)
    apart = _seconds(lambda: [show(piece) for piece in pieces])
    at_once = _seconds(lambda: show(whole))
    assert at_once < 8 * apart


def test_hits_that_are_alike_cost_no_more():
    """The same with 12,800 keys of 60 characters that differ in six of them. The values are looked up whole, so it
    does not matter how much of a value its neighbours share."""
    keys = ["api_key=" + "Q" * 20 + f"{i:06d}" + "Z" * 26 for i in range(12800)]
    pieces = [" ".join(keys[i:i + 400]) for i in range(0, len(keys), 400)]
    whole = " ".join(keys)
    apart = _seconds(lambda: [masking.masked(piece, SECRETS) for piece in pieces])
    at_once = _seconds(lambda: masking.masked(whole, SECRETS))
    assert at_once < 8 * apart


def test_a_text_built_against_the_pieces_costs_about_what_a_pass_per_hit_costs():
    """Ten phone numbers and an assignment with spaces hold every pair of characters that stands between two keys, so
    the text has no place to cut; a token of 30,000 characters makes every look around a new mask a long one. Left to
    finish, the pieces take some 50 times as long as a pass per hit. They stop after a set number of steps and the
    pass per hit runs: about 1.2 times its own cost in all. The line is at 4 times."""
    text = " ".join([f"9876{d} 43210," for d in range(10)] + ["secret = tttttttt1", "token=" + "x" * 30000]
                    + [f"token=v{i:07d}" for i in range(6000)])
    assert masking.masked(text, SECRETS + PERSONAL) == plain(text, SECRETS + PERSONAL)
    loop = _seconds(lambda: plain(text, SECRETS + PERSONAL))
    helper = _seconds(lambda: masking.masked(text, SECRETS + PERSONAL))
    assert helper < 4 * loop
