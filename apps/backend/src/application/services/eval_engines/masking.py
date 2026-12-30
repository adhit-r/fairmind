"""Masking every hit in a text, without reading the whole text once per hit."""

from bisect import bisect_right
from heapq import heappop, heappush
from typing import Dict, Iterable, List, Set, Tuple

from .detectors import Detector, mask, scan

FEW = 1 << 10  # up to this many hits get a pass per hit: a character, that costs what the pieces cost at their slowest
GRAM = 8  # characters in the mark a value is looked for by
STEP = 1 << 12  # a step in a piece is allowed for every so many characters a pass per hit would read, and
SLACK = 1 << 6  # this many a hit besides; a text that needs more gets the pass per hit


class _Costly(Exception):
    """The pieces have used their steps and are not done."""


def masked(text: str, detectors: Iterable[Detector]) -> str:
    """The text after `text = text.replace(value, mask(value))` for every hit of scan, in scan's order.

    That loop reads the whole text once per hit. With many hits, the text is cut where no hit can ever lie across the
    cut, and the same loop runs on each piece over the values that are in it. The answer is the same in every case: a
    hit inside another hit, a hit met twice, a hit that only appears once an earlier mask is in place. A text built so
    that the pieces cost more than the loop gets the loop, after the pieces have cost a fraction of it.
    """
    values = [value for _, value in scan(text, detectors) if mask(value) != value]
    if len(values) > FEW and all(map(mask, values)):  # a mask of nothing has no first or last character to cut by
        try:
            return _in_pieces(text, values)
        except _Costly:
            pass
    for value in values:
        text = text.replace(value, mask(value))
    return text


def _in_pieces(text: str, values: List[str]) -> str:
    turns: Dict[str, List[int]] = {}  # a value -> its places in the loop
    for turn, value in enumerate(values):
        turns.setdefault(value, []).append(turn)
    size = min(GRAM, min(map(len, turns)))
    allowed, spent = len(values) * (SLACK + len(text) // STEP), 0

    # A value is looked for where its mark is: `size` characters of it. shapes[mark] says how far before the mark a
    # value with that mark starts and how long it is, so one slice of the text there is the value or is not. A value
    # takes the mark that adds the fewest slices: none where a value of its length already has that mark at that place.
    shapes: Dict[str, Set[Tuple[int, int]]] = {}
    ahead = behind = 0  # the most that a mark starts after its value does, and that a value ends after its mark starts

    def added(value: str, before: int) -> int:
        held = shapes.get(value[before:before + size], ())
        return 0 if (before, len(value)) in held else 1 + len(held)

    for value in turns:
        last = len(value) - size
        before = min(range(0, last + 1, max(1, last // 4)), key=lambda at: added(value, at))
        shapes.setdefault(value[before:before + size], set()).add((before, len(value)))
        ahead, behind = max(ahead, before), max(behind, len(value) - before)

    # No value lies across two characters that no value holds side by side, so the text is cut between them. The two
    # stay side by side while the loop runs because a mask starts and ends as its value does; where it does not (a card
    # number that ends in a space), the character that can be lost is no place to cut.
    joined = {value[at:at + 2] for value in turns for at in range(len(value) - 1)}  # in Python, so other threads get a turn
    lost_end = {value[-1] for value in turns if mask(value)[-1] != value[-1]}
    lost_start = {value[0] for value in turns if mask(value)[0] != value[0]}

    def present(piece: str, low: int, high: int) -> Set[str]:
        """The values in the piece whose mark starts in piece[low:high]."""
        nonlocal spent
        there = set()
        for spot in range(max(low, 0), min(high, len(piece) - size + 1)):
            for before, length in shapes.get(piece[spot:spot + size], ()):
                start = spot - before
                spent += 1
                if 0 <= start <= len(piece) - length:
                    spent += length >> 8
                    if (value := piece[start:start + length]) in turns:
                        there.add(value)
                if spent > allowed:
                    raise _Costly
        return there

    def settle(piece: str) -> str:
        """The loop over one piece. Only a value in the piece changes it, so the turn that counts next is the earliest
        one of a value that is there."""
        nonlocal spent
        found = present(piece, 0, len(piece))
        idle = list(found)  # values to give their next turn: new in the piece, or not there at their last turn
        due: List[Tuple[int, str]] = []
        turn = -1
        while True:
            for value in idle:
                later = turns[value]
                following = bisect_right(later, turn)
                if following < len(later):
                    heappush(due, (later[following], value))
            idle = []
            while due:
                turn, value = heappop(due)
                parts = piece.split(value)
                if len(parts) > 1:
                    break
                idle.append(value)
            else:
                return piece
            cover = mask(value)
            piece, at = cover.join(parts), 0
            idle.append(value)
            spent += len(idle) + (len(parts) - 1) * min(len(piece), len(cover) + ahead + behind)
            if spent > allowed:
                raise _Costly
            for part in parts[:-1]:  # a mask can complete a value that was not in the piece before, where they overlap
                at += len(part)
                new = present(piece, at - behind + 1, at + len(cover) + ahead) - found
                found |= new
                idle += new
                at += len(cover)

    out: List[str] = []
    done, end = 0, len(text)  # text[:done] is in out
    for at in range(end - size + 1):
        if at < done or text[at:at + size] not in shapes:
            continue
        low, high = at, at + size
        while low > done and (text[low - 1:low + 1] in joined or text[low - 1] in lost_end or text[low] in lost_start):
            low -= 1
        while high < end and (text[high - 1:high + 1] in joined or text[high - 1] in lost_end or text[high] in lost_start):
            high += 1
        out += text[done:low], settle(text[low:high])
        done = high
    out.append(text[done:])
    return "".join(out)
