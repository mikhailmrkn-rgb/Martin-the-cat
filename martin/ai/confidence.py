"""Reading how sure the model says it is, so that a low rating can be followed by a second look.

The model rates its answers when it is asked how sure it is ("Q3: 7/10", "3. (7)", "confidence: 6/10"). An answer
it rates under 8 is one it doubts, and Martin has the model check exactly those again before the user sees them.
"""

import re

PAIR = re.compile(r"(?i)(?<![\d.])(?:q(?:uestion)?\s*|answer\s*|task\s*|#)?(\d{1,2})\b\s*(?:[:.)=\-–—|]|→|->)\s*"
                  r"(?:confidence\s*(?:of|is|=|:)?\s*)?\(?(\d{1,2})\)?(?:\s*/\s*10)?\b")
RANGE = re.compile(r"(?i)\b(\d{1,2})\s*(?:-|–|—|to|through)\s*(\d{1,2})\s*(?:[:=]|→|->)\s*\(?(\d{1,2})\)?(?:\s*/\s*10)?\b")
OUT_OF_TEN = re.compile(r"\b(\d{1,2})\s*/\s*10\b")


def ratings(text):
    """{answer number: rating} for numbered ratings, found after the word "confidence"; or {0: rating, ...} (the
    key 0 is "this answer") for ratings out of 10 that carry no number."""
    text = (text or "").replace("*", "")
    at = [m.start() for m in re.finditer(r"(?i)confiden", text)]
    region = text[at[-1]:] if at else ""
    found = {}
    for m in RANGE.finditer(region):
        a, b, r = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= a < b <= 30 and 1 <= r <= 10:
            for n in range(a, b + 1):
                found.setdefault(n, r)
    for m in PAIR.finditer(region):
        n, r = int(m.group(1)), int(m.group(2))
        if 1 <= n <= 30 and 1 <= r <= 10:
            found.setdefault(n, r)
    if not found:
        single = [int(m.group(1)) for m in OUT_OF_TEN.finditer(text) if 1 <= int(m.group(1)) <= 10]
        if single:
            found[0] = min(single)
    return found


def low_ratings(text, below=8, floor=1):
    """Which answers the model itself rated from `floor` up to (not including) `below` out of 10: a sorted list
    of numbers, [0] for an answer without a number, [] when nothing is doubted (or nothing is rated). The floor
    leaves out the lowest ratings: 1 to 3 is how the model says "I couldn't find it" or "I don't know", and
    looking again can't fix that."""
    return sorted(n for n, r in ratings(text).items() if floor <= r < below)


def describe(low):
    """"answer 3", "answers 3 and 8", "answers 3, 4 and 8" (or "your answer")."""
    low = [n for n in low if n]
    if not low:
        return "your answer"
    if len(low) == 1:
        return "answer %d" % low[0]
    return "answers " + ", ".join(str(n) for n in low[:-1]) + " and %d" % low[-1]
