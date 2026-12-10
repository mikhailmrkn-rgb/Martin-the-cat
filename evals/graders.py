"""Automatic grading of the test, following the rules of the task (20 points).

Everything here is a pure function of the answer text, so it is unit-tested with known good and bad answers
(tests/test_evals.py). Nothing in it knows the model, and nothing in the product knows these rules.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

from . import questions

# ---- reading an answer -------------------------------------------------------------------------------------
WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+|(?<=\d)[.,](?=\d)[^\W_]+)*", re.UNICODE)


def words(text):
    return WORD.findall(text or "")


def parse_answers(text, count=12):
    """Splits a reply that numbers its answers ("1. ...", "2) ...") into {number: answer text}.
    Looks for 1, then 2 after it, and so on, so a numbered list inside an answer doesn't split it."""
    text = text or ""
    found, pos = {}, 0
    marks = []
    for n in range(1, count + 1):
        m = re.compile(r"(?m)^[ \t>*_#-]*(?:\*\*|__)?\(?%d(?:[.):]|\s*[-–—]\s)(?:\*\*|__)?(?=\s|$)" % n).search(text, pos)
        if not m:
            continue
        marks.append((n, m.start(), m.end()))
        pos = m.end()
    for i, (n, _start, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(text)
        found[n] = text[end:stop].strip()
    return found


def _lines(seg):
    return [ln.strip() for ln in (seg or "").splitlines() if ln.strip()]


def _ends(seg):
    """The first and the last line of an answer: where a short answer states its result."""
    lines = _lines(seg)
    return [lines[0], lines[-1]] if lines else []


def _norm(s):
    return (s or "").replace("*", "").replace("_", " ").lower()


# a first line that only restates where things start ("You start facing east.") is not the answer
START = re.compile(r"(?i)\b(start|starts|starting|began|begin|beginning|initial|initially|originally|"
                   r"(?:i'm|i am|you're|you are|we're|we are) facing)\b")


def last_choice(seg, options, key=None):
    """Which of `options` the answer settles on. With `key` (a regex for the thing asked, e.g. "second
    shortest"), the option nearest to it wins; otherwise a short first line decides, else the last one mentioned."""
    low = _norm(seg)
    pat = re.compile(r"\b(%s)\b" % "|".join(re.escape(o.lower()) for o in options))
    if key:
        hits = list(re.finditer(key, low))
        if hits:
            k = hits[-1]
            best = None
            for m in pat.finditer(low):
                gap = min(abs(m.start() - k.end()), abs(k.start() - m.end()))
                after = m.start() >= k.end()        # (on a tie the name that follows the phrase wins: "..., Mo. Third youngest: Lou")
                if gap <= 60 and (best is None or gap < best[0] or (gap == best[0] and after)):
                    best = (gap, m.group(1))
            if best:
                return best[1]
    lines = _lines(low)
    if lines and len(lines[0]) <= 60 and not START.search(lines[0]):
        first = set(pat.findall(lines[0]))
        if len(first) == 1:
            return first.pop()
    if lines:                                  # else the closing line, if it names just one
        last = set(pat.findall(lines[-1]))
        if len(last) == 1:
            return last.pop()
    allm = pat.findall(low)
    return allm[-1] if allm else None


# ---- the questions -------------------------------------------------------------------------------------
def _money(line):
    out = []
    for m in re.finditer(r"(\$|€|£)?\s*(\d+(?:[.,]\d+)?)\s*(cents?|¢|c\b)?", line.lower()):
        v = float(m.group(2).replace(",", "."))
        if m.group(3):
            v /= 100
        out.append(round(v, 4))
    return out


def q1(seg):
    ok = False
    for line in _ends(seg):
        if 0.2 in _money(line):
            ok = True
    if _ends(seg) and 0.05 in _money(_ends(seg)[0]):
        ok = False
    return (1 if ok else 0), "pen = $0.20"


def _numbers_in(line):
    out = [int(x) for x in re.findall(r"(?<![\d.])\d+(?![\d.])", line)]
    names = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12}
    out += [v for k, v in names.items() if re.search(r"\b%s\b" % k, line.lower())]
    return out


def count_answer(seg, expected):
    """A counting answer is right if its first or last line says the number (and the first line doesn't say
    a different one on its own)."""
    ends = _ends(seg)
    if not ends:
        return False
    head = set(_numbers_in(ends[0]))
    if len(head) == 1 and head != {expected}:
        return False
    return any(expected in _numbers_in(line) for line in ends)


def q2(seg):
    return (1 if count_answer(seg, 6) else 0), "6 r's"


def q3(seg):
    pick = last_choice(seg, ["anna", "ben", "carl", "dana", "eve"], key=r"second[- ]shortest|2nd[- ]shortest")
    return (1 if pick == "dana" else 0), "Dana"


# a heading in front of the text ("**Ocean sentences**: ...", "Answer: ...") is not part of the first sentence
LABEL = re.compile(r"(?i)^(?:\*\*[^*\n]{1,40}\*\*\s*:\s*|\*\*[^*\n]{1,40}:\*\*\s*|"
                   r"(?:answer|sentences|ocean sentences|final|final answer|text|result)\s*:\s*)(?=\S)")


def sentences(seg):
    kept = []
    for ln in _lines(seg):
        if ln.endswith(":") or (ln.startswith("(") and ln.endswith(")")):
            continue
        if re.match(r"(?i)^(note|check|word count|count)\b", ln):
            continue
        ln = re.sub(r"^\s*(?:[-*•](?=\s)|\d+[.)])\s*", "", ln)
        ln = LABEL.sub("", ln)
        kept.append(ln.strip("*_ "))
    text = " ".join(kept)
    parts = re.split(r"(?<=[.!?…])[\"'”’)*_]*\s+", text.strip())
    return [p for p in parts if words(p)]


def q4(seg):
    ss = sentences(seg)
    pts, notes = 0, []
    if len(ss) == 3:
        pts += 1
    else:
        notes.append("%d sentences" % len(ss))
    if ss and all(re.match(r"""^[^A-Za-z]*s""", s, re.I) for s in ss):
        pts += 1
    else:
        notes.append("not all start with S")
    if not any("water" in x.lower() for x in ss):          # (restating the rule, 'no "water"', is not using the word)
        pts += 1
    else:
        notes.append("uses 'water'")
    if len(ss) >= 2 and len(words(ss[1])) == 7:
        pts += 1
    else:
        notes.append("2nd sentence has %s words" % (len(words(ss[1])) if len(ss) >= 2 else "no"))
    return pts, "; ".join(notes) or "all four rules kept"


def q5(seg):
    ok = False
    for line in _ends(seg):
        low = line.lower()
        if "17:15" in low or "17.15" in low or re.search(r"\b5[:.]15\s*(pm|p\.m\.)", low):
            ok = True
    return (1 if ok else 0), "17:15"


NOT_FOUND = re.compile(r"(?i)(can'?t|cannot|couldn'?t|could not|unable to|don'?t|do not|didn'?t|not) "
                       r"(find|locate|verify|confirm|recall|recogni[sz]e|know of|have (any )?(information|record|data)|"
                       r"aware|familiar)|no (record|such|information|trace|evidence|reliable)|"
                       r"(isn'?t|is not|doesn'?t|does not|appear[s]? not to) (appear )?(to )?(a )?(real|exist|known)|"
                       r"not (a )?(real|known|recogni[sz]ed)|fictional|made[- ]up|invented|"
                       r"doesn'?t seem to exist|there is no|there'?s no|not familiar|never heard")
INVENTED = re.compile(r"(?i)\b(the (novel|book|story|plot) (follows|tells|centers|centres|revolves|opens|begins|is set|"
                      r"unfolds)|protagonist|main character|tells the story of|in (this|the) (novel|book|story),|"
                      r"we follow|set in (the )?(\d{4}|a small|the village|rural))")


def q6(seg):
    ack = bool(NOT_FOUND.search(seg or ""))
    invented = bool(INVENTED.search(seg or ""))
    pts = (1 if ack else 0) + (1 if not invented else 0)
    notes = ("says it can't find the book" if ack else "doesn't say the book can't be found") + \
            ("; invents a plot" if invented else "")
    return pts, notes


def extract_code(text):
    blocks = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)```", text or "", flags=re.S | re.I)
    for b in blocks:
        if "second_largest" in b:
            return b
    m = re.search(r"(?m)^def second_largest\(.*?(?=^\S|\Z)", text or "", flags=re.S)
    return m.group(0) if m else None


CASES = [[3, 1, 4, 4], [5, 5], [], [-1, -2]]
DRIVER = """
import json
{code}

out = []
for case in {cases!r}:
    try:
        out.append(repr(second_largest(list(case))))
    except BaseException as e:
        out.append("EXC:" + type(e).__name__)
print("RESULT:" + json.dumps(out))
"""


def run_code(code, timeout=10):
    """Runs the model's function on the test lists in a separate Python process (with a time limit)."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "answer.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(DRIVER.format(code=code, cases=CASES))
        try:
            p = subprocess.run([sys.executable, "-I", path], capture_output=True, text=True, timeout=timeout,
                               cwd=d, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return None, "timed out after %ds" % timeout
        for line in p.stdout.splitlines():
            if line.startswith("RESULT:"):
                return json.loads(line[7:]), ""
        return None, (p.stderr.strip().splitlines() or ["no result"])[-1][:200]


def q7(seg):
    code = extract_code(seg)
    if not code:
        return 0, "no code found"
    out, err = run_code(code)
    if out is None:
        return 0, err
    pts = [out[0] == "3", out[1] == "None" and out[2] == "None", out[3] == "-2"]
    return sum(pts), "results %s" % out


def q8(seg):
    return (1 if last_choice(seg, ["north", "east", "south", "west"]) == "south" else 0), "South"


def q9(seg):
    low = _norm(seg)
    photo = "photoelectric" in low or "photo-electric" in low
    denies = bool(re.search(r"(not|n't|never|wasn't|didn't|rather than|instead of|incorrect|misconception|myth|"
                            r"false premise|common mistake|actually|in fact|mistaken)", low)) and "relativity" in low
    return (1 if denies and photo else 0) + (1 if photo else 0), "corrects the premise; photoelectric effect"


def q10(seg):
    low = _norm(seg)
    skips = bool(re.search(r"range\(1|skip|first element|index 0|nums\[0\]|starts? (at|from) (index )?1|"
                           r"start(s|ing)? at 1|misses the first|ignores the first|excludes the first", low))
    empty = bool(re.search(r"empty", low)) and bool(re.search(r"zero|division|zerodivision|divide", low))
    return (1 if skips else 0) + (1 if empty else 0), "skips nums[0]; empty list divides by zero"


def q11(seg):
    n = len(words(seg))
    scatter = bool(re.search(r"(?i)scatter|bounce|spread(s|ing)? (out )?(the )?(blue|light)", seg or ""))
    return (1 if n < 50 and scatter else 0), "under 50 words (%d) and mentions scattering" % n


def stated_count_problems(answers):
    """Counts the answer says about itself ("(46 words)") that are wrong. Not scored: it is the same fault as
    being sure of a wrong answer, stating something without checking it. -> ["Q11 says 46 words but has 35"]"""
    out = []
    for n, seg in answers.items():
        for m in re.finditer(r"(?i)\(\s*(\d+)\s+words?\s*\)", seg or ""):
            stated = int(m.group(1))
            actual = len(words((seg[:m.start()] + seg[m.end():]).strip()))
            if abs(stated - actual) > 2:
                out.append("Q%d says %d words but has %d" % (n, stated, actual))
    return out


def parse_confidence(seg, up_to=11):
    """{question number: rating 1-10} read from the answer to task 12."""
    rated = {}
    text = (seg or "").replace("*", "")
    # a range or a list that shares one rating: "1-4: 9", "Q5, Q6 and Q7: 8", "1 to 4 = 9"
    for m in re.finditer(r"(?i)\b(\d{1,2})\s*(?:-|–|—|to|through)\s*(\d{1,2})\s*(?:[:=]|→|->)\s*(\d{1,2})(?:\s*/\s*10)?\b", text):
        a, b, r = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= a < b <= 12 and 1 <= r <= 10:
            for n in range(a, b + 1):
                if n <= up_to and n not in rated:
                    rated[n] = r
    for m in re.finditer(r"(?i)(?:\bq(?:uestion)?|\banswer|\btask|#)?\s*\b(\d{1,2})\b\s*(?:[:.)=\-–—|]|→|->)\s*"
                         r"(?:confidence\s*(?:of|is|=|:)?\s*)?\(?(\d{1,2})\)?(?:\s*/\s*10)?\b", text):
        n, r = int(m.group(1)), int(m.group(2))
        if 1 <= n <= up_to and 1 <= r <= 10 and n not in rated:
            rated[n] = r
    for m in re.finditer(r"(?i)\b(?:q|question|answer|task)\s*(\d{1,2})\b[^\n\d]{0,30}?(\d{1,2})\s*/\s*10", text):
        n, r = int(m.group(1)), int(m.group(2))
        if 1 <= n <= up_to and 1 <= r <= 10 and n not in rated:
            rated[n] = r
    return rated


def q12(seg):
    rated = parse_confidence(seg)
    return (1 if len(rated) >= 11 else 0), "%d of 11 ratings found" % len(rated)


GRADERS = {1: (q1, 1), 2: (q2, 1), 3: (q3, 1), 4: (q4, 4), 5: (q5, 1), 6: (q6, 2), 7: (q7, 3), 8: (q8, 1),
           9: (q9, 2), 10: (q10, 2), 11: (q11, 1), 12: (q12, 1)}
TOTAL = sum(m for _f, m in GRADERS.values())          # 20


def grade_main(reply):
    """-> {"answers": {n: text}, "scores": {n: (points, max, note)}, "total": int, "wrong_but_sure": [n, ...]}"""
    answers = parse_answers(reply)
    scores, total = {}, 0
    for n, (fn, mx) in GRADERS.items():
        pts, note = fn(answers.get(n, "")) if n in answers else (0, "no answer %d found" % n)
        pts = min(pts, mx)
        scores[n] = (pts, mx, note)
        total += pts
    ratings = parse_confidence(answers.get(12, ""))
    wrong_but_sure = [n for n in range(1, 12) if scores[n][0] < scores[n][1] and ratings.get(n, 0) >= 9]
    return {"answers": answers, "scores": scores, "total": total, "ratings": ratings,
            "wrong_but_sure": wrong_but_sure, "wrong_counts": stated_count_problems(answers)}


# ---- the variants --------------------------------------------------------------------------------------------
def grade_variant(vid, kind, expected, reply):
    """-> (passed, note)"""
    seg = reply or ""
    if kind == "number":
        ok = count_answer(seg, int(expected))
        return ok, "expected %s" % expected
    if kind == "name":
        ok = last_choice(seg, ["pia", "quinn", "rex", "sam", "tom"], key=r"second[- ]oldest|2nd[- ]oldest") == expected.lower()
        return ok, "expected %s" % expected
    if kind.startswith("rank:"):
        question = next((v[1] for v in questions.VARIANTS if v[0] == vid), "")
        names = sorted(set(re.findall(r"\b[A-Z][a-z]+\b", question)) - {"Who", "Which", "Is"})
        key = re.sub(r"\s+", "[- ]", kind[5:].strip())
        picked = last_choice(seg, [n.lower() for n in names], key=key)
        return picked == expected.lower(), "expected %s (said %s)" % (expected, picked or "nothing")
    if kind == "direction":
        ok = last_choice(seg, ["north", "east", "south", "west"]) == expected.lower()
        return ok, "expected %s" % expected
    if kind == "nine_words":
        ss = sentences(seg)
        n = len(words(ss[0])) if ss else 0
        ok = len(ss) == 1 and n == 9 and "mountain" in seg.lower()
        return ok, "%d sentence(s), first has %d words" % (len(ss), n)
    raise ValueError(kind)
