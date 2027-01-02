"""Windows an agent opens in its terminal (question, permission, menu, first-run screen), read from the styled screen so
the Chat view can show and answer them. Nothing here talks to tmux: text in, description out.

Every agent ends such a window with a line of keys ("enter to select · esc to cancel"): that line finds the window,
and each key on it becomes a button."""
import hashlib
import re

_SEQ = re.compile(r"\x1b\[([0-9;:]*)([A-Za-z])|\x1b\][^\x1b\x07]*(?:\x1b\\|\x07)|\x1b[()][A-Z0-9]|[\x0e\x0f]")
PLAIN = ("", "", False, False, False)  # fg, bg, bold, dim, reverse


class Line:
    __slots__ = ("text", "st")

    def __init__(self, text="", st=()):
        self.text, self.st = text, list(st)

    def cut(self, a, b=None):
        return Line(self.text[a:b], self.st[a:b])

    def at(self, i):
        return self.st[i] if 0 <= i < len(self.st) else PLAIN

    def first(self):
        """Column of the first visible character, -1 on a blank line."""
        return len(self.text) - len(self.text.lstrip()) if self.text.strip() else -1


def _sgr(cur, codes):
    fg, bg, bold, dim, rev = cur
    p = [int(x) if x.isdigit() else 0 for x in re.split("[;:]", codes)] if codes else [0]
    i = 0
    while i < len(p):
        c = p[i]
        if c == 0:
            fg, bg, bold, dim, rev = PLAIN
        elif c == 1:
            bold = True
        elif c == 2:
            dim = True
        elif c == 22:
            bold = dim = False
        elif c == 7:
            rev = True
        elif c == 27:
            rev = False
        elif c in (38, 48) and i + 1 < len(p):
            n = 3 if p[i + 1] == 5 else 5
            v = ";".join(map(str, p[i + 1:i + n]))
            if c == 38:
                fg = v
            else:
                bg = v
            i += n - 1
        elif c == 39:
            fg = ""
        elif c == 49:
            bg = ""
        elif 30 <= c <= 37 or 90 <= c <= 97:
            fg = str(c)
        elif 40 <= c <= 47 or 100 <= c <= 107:
            bg = str(c)
        i += 1
    return fg, bg, bold, dim, rev


def lines(ansi):
    """Screen given by `tmux capture-pane -e`, as lines whose characters keep their style."""
    out, cur = [], PLAIN
    for raw in ansi.split("\n"):
        text, st, i = [], [], 0
        for m in _SEQ.finditer(raw):
            part = raw[i:m.start()]
            text.append(part)
            st += [cur] * len(part)
            if m[2] == "m":
                cur = _sgr(cur, m[1])
            i = m.end()
        text.append(raw[i:])
        st += [cur] * (len(raw) - i)
        out.append(Line("".join(text), st))
    while out and not out[-1].text.strip():
        out.pop()
    return out


# ---- the line of keys

_KEY = (r"esc(?:ape)?(?:/ctrl\+c)?|enter(?:/space)?|space|shift\+tab|tab|(?:ctrl|alt)\+[a-z\]\[](?: [a-z])?|↑/↓|↑↓|←/→|⇆|[↑↓←→]")
_PAIR = re.compile(rf"^({_KEY}|[a-z](?= to ))\s+(?:to\s+)?(\S.*)$", re.I)
_RPAIR = re.compile(r"^(\S.*?)\s+(ctrl\+[a-z])$", re.I)
_NAV = {"↑/↓", "↑↓", "↑", "↓", "←/→", "←", "→", "⇆"}
_SKIP = re.compile(r"^(?:ctrl\+g|ctrl\+x r|ctrl\+b|ctrl\+f)$|^alt\+", re.I)


def _segs(text):
    """(column, text) of the parts of a line separated by a dot or by two spaces."""
    out, i = [], 0
    for m in re.finditer(r"\s+[·•]\s+|\s{2,}", text):
        out.append((i, text[i:m.start()]))
        i = m.end()
    out.append((i, text[i:]))
    return [(c, s.strip()) for c, s in out if s.strip()]


def hints(text):
    """[(key, action)] of a line of keys, else []."""
    segs = [s for _, s in _segs(re.sub(r"^\s*Keyboard:\s*", "", text))]
    got = [(m[1].lower(), m[2].strip()) for s in segs if (m := _PAIR.match(s))]
    if not got or len(got) * 2 < len(segs) or not any(k.startswith(("esc", "enter")) or k in _NAV for k, _ in got):
        return []
    return got


def _send(key):
    """Key of a hint -> name for tmux send-keys."""
    k = key.lower()
    if k.startswith("esc"):
        return "Escape"
    if k.startswith("enter"):
        return "Enter"
    if k.startswith("ctrl+"):
        return " ".join(["C-" + k[5], *k[6:].split()])
    return {"space": "Space", "tab": "Tab", "shift+tab": "BTab", "←": "Left", "→": "Right", "↑": "Up", "↓": "Down"}.get(k, k)


# ---- where the window is

_RULE = re.compile(r"^\s?[─▔━]{10,}")
_PI_RULE = re.compile(r"^──.*─\s*$")  # pi writes in the border of its message box: "── ⠧ Working ───", "─── ↑ 3 more ───"
_DASH = re.compile(r"^\s*[╌┄]{10,}\s*$")


def _ungutter(l):
    """opencode draws its blocks behind a bar on the left."""
    m = re.match(r"^\s*┃", l.text)
    return l.cut(m.end()) if m else l


def _foot(L, lo, hi, span=3):
    """(first line of keys, its pairs) at the bottom of L[lo:hi]; a narrow terminal wraps it over several lines."""
    idx = [i for i in range(lo, hi) if L[i].text.strip()][-span:]
    for n in range(1, len(idx) + 1):
        if n > 1 and idx[-n] != idx[-n + 1] - 1:
            break
        h = hints(" ".join(L[i].text.strip() for i in idx[-n:]))
        if h:
            if n < len(idx) and idx[-n - 1] == idx[-n] - 1 and not _CUT.match(L[idx[-n - 1]].text) and hints(L[idx[-n - 1]].text):  # its first half, one line up
                n += 1
                h = hints(" ".join(L[i].text.strip() for i in idx[-n:])) or h
            return idx[-n], h
    return None, []


def _modal(L):
    """opencode picker drawn over the page: its own background, "esc" at the right of its first line."""
    for i, l in enumerate(L):
        for m in re.finditer(r"\besc(?=\s|$)", l.text):
            bg = l.at(m.start())[1]
            a = m.start()
            while a and l.at(a - 1)[1] == bg:
                a -= 1
            b = m.end()
            while b < len(l.text) and l.at(b)[1] == bg:
                b += 1
            if b - a < 40 or a < 4 or not bg or not l.text[a:m.start()].strip() or len(l.text[a:m.start()].rstrip()) > m.start() - a - 4:
                continue
            j = i
            while j + 1 < len(L) and L[j + 1].at(a)[1] == bg:
                j += 1
            if j > i + 1:
                return [x.cut(a, b) for x in L[i:j + 1]], bg
    return None, ""


def _rules(who, L):
    return [i for i, l in enumerate(L) if _RULE.match(l.text) or who == "pi" and _PI_RULE.match(l.text)]


def _input(who, L):
    """The agent shows its usual message box: no window is open."""
    rules = _rules(who, L)
    if who == "claude":
        return len(rules) > 1 and any(L[a + 1].text.startswith("❯") for a in rules[-3:-1])
    if who == "pi":
        return len(rules) > 1
    if who == "opencode":
        return any(re.match(r"^\s*╹▀{10,}", l.text) for l in L)
    return False  # agy: see term.agy_screen


def _area(who, L):
    """(lines, line of keys, its pairs, picker background, line above) of the open window, or None."""
    rules = _rules(who, L)
    if who == "claude":
        if _input(who, L):
            return None
        at, h = _foot(L, 0, len(L))
        if at is None:
            return None
        top = max((i for i in rules if i < at), default=-1)
        return L[top + 1:at], L[at], h, "", ""
    if who == "pi":
        if len(rules) < 2:
            return None
        a, b = rules[-2], rules[-1]
        at, h = _foot(L, a + 1, b)
        if at is None:  # session picker: its keys are at the top
            at = next((i for i in range(a + 1, b) if len(hints(L[i].text)) > 1 or re.match(r"^tab scope\b", L[i].text)), None)
            return (L[a + 1:b], Line(), [("esc", "close"), ("enter", "select")], "", "") if at is not None else None
        return L[a + 1:at], L[at], h, "", ""
    if who == "agy":
        for at in [i for i in range(len(L)) if L[i].text.strip()][:-9:-1]:
            h = hints(L[at].text)
            if h and "tab complete" not in L[at].text.lower() and not re.match(r"^esc to cancel\b", L[at].text):
                top = max((i for i in rules if i < at), default=-1)
                return L[top + 1:at], L[at], h, "", L[top - 1].text.strip() if top > 0 else ""
        return None
    if who == "opencode":
        box, bg = _modal(L)
        if box:
            return box, Line(), [("esc", "close"), ("enter", "select")], bg, ""
        if _input(who, L):
            return None
        bar = [i for i, l in enumerate(L) if re.match(r"^\s*┃", l.text)]
        if not bar:
            return None
        top = bar[-1]
        while top - 1 in bar:
            top -= 1
        B = [_ungutter(l) for l in L[top:bar[-1] + 1]]
        at = next((i for i in range(len(B) - 1, -1, -1) if B[i].text.strip()), None)
        if at is None:
            return None
        h = hints(B[at].text) or [(m[1].lower(), m[2]) for _, s in _segs(B[at].text) if (m := _PAIR.match(s))]
        return (B[:at], B[at], h, "", "") if any(k.startswith(("esc", "enter")) for k, _ in h) else None
    return None


# ---- what it says

_CUT = re.compile(r"^\s*([↑↓]) (\d+) more lines?\s*$")  # the terminal is too short for the window
_BAR = re.compile(r"\s{2,}[▀▄█▐]\s*$")  # opencode: scroll bar of a text longer than its box
_CUR = "❯>→›"
_GLYPH = {"claude": "❯", "agy": ">", "pi": "→›"}
_NUM = re.compile(rf"^(\s*)([{_CUR}]?)(\s*)(\d{{1,2}})\.\s+(?:(\[[^\]]?\])\s+)?(\S.*?)\s*$")
_NEXT = re.compile(rf"^\s*([{_CUR}]?)\s*(Next|Submit|Done|Continue)\s*$")
_MORE = re.compile(rf"^\s*([{_CUR}]?)\s*▸\s+(\S.*?)\s*$")
_FREE = re.compile(r"^(?:type (?:something|your own)|write-in|something else\b|other…?$|tell claude what to change)", re.I)
_MARK = re.compile(rf"^[\s{_CUR}┃▪✔✓✗✘⚠●◉○◯△]*")
_NO = re.compile(r"^(?:no\b|reject\b|deny\b)", re.I)


def _opt(label, desc="", cur=False, check=None, **kw):
    return {"label": label, "desc": desc, "cur": cur, "check": check, **kw}


def _numbered(R):
    """Options "1. …" at the bottom of the window: (first line, line after, options)."""
    rows = {i: m for i, l in enumerate(R) if (m := _NUM.match(l.text))}
    seq = []
    for i in sorted(rows, reverse=True):
        n = int(rows[i][4])
        if not seq or n == int(rows[seq[0]][4]) - 1:
            seq.insert(0, i)
        if n == 1:
            break
    if not seq or int(rows[seq[0]][4]) != 1 and not any(rows[i][2] for i in seq):
        return None
    opts, end, i = [], seq[-1] + 1, seq[0]
    col = 0
    tone = PLAIN
    while i < len(R):
        l, m = R[i], rows.get(i) if i in seq else None
        if m:
            col = m.start(6)
            tone = l.at(col)
            lab, _, rest = re.sub(r"\s{2,}", "\0", m[6]).partition("\0")
            opts.append(_opt(lab, rest.replace("\0", " "), bool(m[2]), None if m[5] is None else m[5] != "[ ]" and m[5] != "[]", _tone=tone[0], _n=l.at(m.start(4))[0]))
            end = i + 1
        elif (m := _NEXT.match(l.text)) and i > seq[-1]:
            opts.append(_opt(m[2], "", bool(m[1]), None, next=True, _tone="", _n=""))
            end = i + 1
        elif (m := _MORE.match(l.text)) and i > seq[-1]:
            opts.append(_opt(m[2], "", bool(m[1]), None, _tone="", _n=""))
            end = i + 1
        elif l.text.strip():
            c = l.first()
            if c < col - 4 or i > end or re.match(r"\s*>(\s|$)", l.text):
                break
            t, same = l.text.strip(), l.at(c)[0] == tone[0] and not l.at(c)[3]
            if same and c <= col:
                opts[-1]["label"] += " " + t
            else:
                opts[-1]["desc"] = (opts[-1]["desc"] + " " + t).strip()
            end = i + 1
        elif i > seq[-1]:
            k = next((j for j in range(i, len(R)) if R[j].text.strip()), None)
            if k is None or not (_NEXT.match(R[k].text) or _MORE.match(R[k].text)):
                break
        i += 1
    if not any(o["cur"] for o in opts):  # opencode only colors the current line
        for k in ("_n", "_tone"):
            odd = [o for o in opts if sum(x[k] == o[k] for x in opts) == 1]
            if len(opts) > 1 and len(odd) == 1 or len(opts) == 2 and k == "_n" and odd:
                (odd[0] if len(odd) == 1 else max(odd, key=lambda o: _vivid(o[k])))["cur"] = True
                break
    return seq[0], end, opts


def _vivid(rgb):
    """How colored a "2;r;g;b" color is: a gray gives 0."""
    p = [int(x) for x in rgb.split(";")[1:] if x.isdigit()] if rgb.startswith("2;") else []
    return max(p) - min(p) if p else 0


def _split(l, col):
    """(label, detail) of a line: cut at two spaces or where the color changes."""
    t, c = l.text.rstrip(), l.at(col)
    for i in range(col + 1, len(t)):
        s = l.at(i)
        if t[i] == " " and t[i + 1:i + 2] == " " or t[i] != " " and t[i - 1] == " " and (s[0] != c[0] or s[3] != c[3]):
            return t[col:i].strip(), re.sub(r"\s{2,}", " ", t[i:]).strip()
    return t[col:].strip(), ""


def _listed(R, bg, who, muted):
    """Options without a number, found around the line that carries the cursor. muted: color of secondary text."""
    at, glyph = None, _GLYPH.get(who, _CUR)
    for i in range(len(R) - 1, -1, -1):
        t = R[i].text
        if not bg and re.match(rf"^\s*[{glyph}]\s+\S", t) or bg and re.match(r"^\s*┃?\s*\S", t) and any(s[1] not in (bg, "") for s in R[i].st[2:12]):
            at = i
            break
    if at is None:
        return None
    col = _MARK.match(R[at].text).end()
    bold = R[at].at(col)[2]

    def kind(i, deep=True):
        l = R[i]
        if not l.text.strip():
            return ""
        if re.fullmatch(r"\s*\(\d+/\d+\)\s*", l.text):
            return "x"  # "3/40": end of a list longer than the screen
        c = _MARK.match(l.text).end()
        s = l.at(c)
        if c == col and i != at and muted and s[0] == muted and not s[2] and i + 1 < len(R) and not R[i + 1].text.strip() \
                and (not i or not R[i - 1].text.strip() or _MARK.match(R[i - 1].text).end() != col):
            return "head"  # the folder above its sessions
        if c != col or i != at and s[2] and not bold:
            k = next((j for j in range(i + 1, len(R)) if R[j].text.strip()), None) if deep and s[2] else None
            return "head" if k is not None and kind(k, False) == "opt" else "x"
        above = R[i - 1].text if i else ""
        return "desc" if s[3] or i != at and muted and s[0] == muted and not _split(l, col)[1] and above.strip() and _MARK.match(above).end() == col else "opt"
    a = b = at
    while a and kind(a - 1) != "x":
        a -= 1
    while b + 1 < len(R) and kind(b + 1) != "x":
        b += 1
    while a < at and kind(a) not in ("opt", "head"):
        a += 1
    if kind(a) == "head" and sum(kind(i) == "head" for i in range(a, b + 1)) == 1:  # a single heading is the title of the list
        a += 1
        while kind(a) != "opt":
            a += 1
    opts, group = [], ""
    for i in range(a, b + 1):
        k = kind(i)
        t = R[i].text[col:].strip()
        if k == "head":
            group = R[i].text.strip()
        elif k == "opt":
            lab, rest = _split(R[i], col)
            opts.append(_opt(lab, rest, i == at, **({"group": group} if group else {})))
            group = ""
        elif k == "desc" and opts:
            opts[-1]["desc"] = (opts[-1]["desc"] + " " + t).strip()
    return a, b + 1, opts


def _tabs(R):
    """Steps of a form ("Color ✔  Pages  Submit") or pages of a menu: (line, title, steps)."""
    for i, l in enumerate(R[:6]):
        segs = _segs(l.text)
        if len(segs) < 2 or len(segs) > 9 or any(len(s) > 40 for _, s in segs):
            continue
        sty = [l.at(c + (len(l.text[c:]) - len(l.text[c:].lstrip()))) for c, _ in segs]
        on = [k for k, s in enumerate(sty) if s[4]] or [k for k, s in enumerate(sty) if s[1] and sum(x[1] == s[1] for x in sty) == 1]
        title = ""
        if on and on[0] and sty[0][2]:
            title, segs, sty = segs[0][1], segs[1:], sty[1:]
            on = [k - 1 for k in on]
        elif not on and segs[-1][1] == "Submit":
            on = [k for k, s in enumerate(sty) if s[2]]
            # "Ask  Color ✔   Submit": the title is bold, the current step inverted
        if len(on) == 1:
            return i, title, [{"label": re.sub(r"\s*[✔✓]$", "", s), "done": bool(re.search(r"[✔✓]$", s)), "on": k == on[0]} for k, (_, s) in enumerate(segs)]
    return None


def _across(l):
    """Buttons side by side on the line of keys (opencode): the current one has its own background."""
    opts, cols = [], []
    for c, s in _segs(l.text):
        if _PAIR.match(s) or _RPAIR.match(s):
            break
        opts.append(_opt(s))
        cols.append(l.text.index(s, c))
    bgs = [l.at(c)[1] for c in cols]
    for o, b in zip(opts, bgs):
        o["cur"] = bgs.count(b) == 1
    if sum(o["cur"] for o in opts) != 1 and len(opts) == 2:
        for o, b in zip(opts, bgs):
            o["cur"] = b == max(bgs, key=_vivid)
    return opts if len(opts) > 1 and sum(o["cur"] for o in opts) == 1 else []


def _blocks(R, code=False):
    """Text above the options: [{"code": bool, "text": str}], one per paragraph. code: it starts inside a file."""
    out, cur = [], []

    def flush():
        if any(x.strip() for x in cur):
            while cur and not cur[-1].strip():
                cur.pop()
            while cur and not cur[0].strip():
                cur.pop(0)
            pad = min((len(x) - len(x.lstrip()) for x in cur if x.strip()), default=0)
            ls = [x[pad:].rstrip() for x in cur]
            if not code and len(ls) > 1 and ls[0].endswith(":") and all(x.startswith(" ") for x in ls[1:]):
                out.append({"code": False, "text": ls.pop(0)})
                ls = [x.strip() for x in ls]
                out.append({"code": True, "text": "\n".join(ls)})
            else:
                out.append({"code": code or bool(re.match(r"\$ |\s*\d+ [+-] ", ls[0]) or re.search(r"─{5}.*[▲●]|[▲●].*─{5}", "\n".join(ls))), "text": "\n".join(ls)})
        cur.clear()
    for l in R:
        if _DASH.match(l.text):
            flush()
            code = not code
        elif re.match(r"^\s*─{10,}\s*$", l.text):
            flush()
            code = False
        elif not l.text.strip() and not code:
            flush()
        else:
            cur.append(l.text)
    flush()
    return out


# Claude refuses by itself a permission nobody answers: this line shows up late and its time runs, the question stays the same.
_CLOCK = re.compile(r"\s*(?:⚠\S*\s*)?Claude Code will automatically \w+ this request in \d+(?::\d\d|\s?(?:m|s|min|sec|minutes?|seconds?)\b)(?: \d+\s?s\b)?"
                    r"(?:, to avoid holding up an unattended session\.?)?".replace(" ", r"\s+"))


def _sig(d):
    """Same window, same question: the cursor, the checked boxes, what is being typed and a countdown do not count."""
    s = [d["title"], d["step"], [t for b in d["body"] if (t := b["text"] if b["code"] else _CLOCK.sub("", b["text"]))], [t["label"] for t in d["tabs"] if not t["on"]], [t["label"] for t in d["tabs"] if t["on"]],
         ["" if o.get("free") else o["label"] for o in d["options"]]]
    return hashlib.sha1(repr(s).encode()).hexdigest()[:16]


def read(who, ansi):
    """The window open in an agent's terminal, or None.

    title, step ("1/2"), tabs, body (paragraphs), options (label, desc, cur, check, free, next), foot (text below the
    options), adjust (left and right change a value), input (it takes text), go and back (buttons that move on), keys (other
    buttons), sig (identity), across (options side by side), cut (lines it has no room for, -1 when unknown), grow (key that
    gives its text more room)."""
    L = lines(ansi) if isinstance(ansi, str) else [x if isinstance(x, Line) else Line(x) for x in ansi]
    a = _area(who, L)
    if not a:
        return None
    R, keyline, h, bg, above = a
    d = {"title": "", "step": "", "tabs": [], "body": [], "options": [], "foot": "", "adjust": False, "input": False, "go": None, "back": "",
         "keys": [], "across": False}
    act = dict(h)
    cut = [(m[1], int(m[2])) for l in R if (m := _CUT.match(l.text))]
    R = [l for l in R if not _CUT.match(l.text)]
    d["cut"], d["grow"] = sum(n for _, n in cut), ""
    if who == "opencode" and not bg and any(_BAR.search(l.text) for l in R):
        R = [l.cut(0, m.start()) if (m := _BAR.search(l.text)) else l for l in R]
        d["cut"], d["grow"] = -1, "C-f" if act.get("ctrl+f") == "fullscreen" else ""
    headless = any(w == "↑" for w, _ in cut)
    top = 0
    t = _tabs(R) if not bg and not headless else None
    if t:
        top, d["title"], d["tabs"] = t[0] + 1, t[1], t[2]
        if not d["title"]:
            d["title"] = next((x.text.strip() for x in R[:t[0]] if x.text.strip()), "")
    opts = _across(keyline)
    if opts:
        d["across"], first, end = True, len(R), len(R)
    else:
        top += bool(bg)
        got = _numbered(R[top:]) or _listed(R[top:], bg, who, keyline.at(keyline.first())[0])
        if got:
            first, end, opts = got[0] + top, got[1] + top, got[2]
        else:
            first = end = len(R)
    head = R[top:first]
    if bg:  # picker: search field, then the key names below the list
        d["title"] = re.sub(r"\s+esc\s*$", "", R[0].text).strip()
        head = []
        for l in R[end:]:
            d["keys"] += [{"k": _send(m[2]), "label": m[1].capitalize()} for _, s in _segs(l.text) if (m := _RPAIR.match(s)) and not _SKIP.match(m[2])]
        end = len(R)
    d["body"] = _blocks(head, headless and any(_DASH.match(l.text) for l in head))
    for b in d["body"]:
        m = re.match(r"^Question (\d+/\d+): ", b["text"])
        if m:
            d["step"], b["text"] = m[1], b["text"][m.end():]
    for b in d["body"][-2:] if not bg else []:
        m = re.match(r"^(?:>|⌕|Search:)[ \t]*(.*)$", b["text"].split("\n")[0])
        if m and not b["code"]:
            b["text"] = "\n".join(x.strip() for x in b["text"].split("\n")[1:])
            d["filter"] = not (not opts and act.get("enter", "").startswith("submit"))
    d["filter"] = bool(d.get("filter") or bg)
    d["body"] = [b for b in d["body"] if b["text"].strip("─ \n")]
    if headless:
        d["title"] = "Permission" if opts and any(_NO.match(o["label"]) for o in opts) else ""
    if not d["title"] and above and re.fullmatch(r"[A-Z][\w ]{2,40}", above):
        d["title"] = above
    if not d["title"] and len(d["body"]) > 1 and len(d["body"][0]["text"]) < 90:
        ls = d["body"][0]["text"].split("\n")
        d["title"] = re.sub(r"^△\s*", "", ls[0]).strip()
        d["body"][0]["text"] = "\n".join(x.strip() for x in ls[1:])
    elif not d["title"] and d["body"] and not d["body"][0]["code"] and "\n" in d["body"][0]["text"]:
        a, _, b = d["body"][0]["text"].partition("\n")
        if len(a) < 60 and not a.endswith(":"):
            d["title"], d["body"][0]["text"] = a.strip(), b
    d["title"] = re.sub(r"^(?:Ask|Questions?)(?: · |$)", "", d["title"])
    d["body"] = [b for b in d["body"] if b["text"].strip()]
    d["foot"] = "\n".join(l.text.rstrip() for l in R[end:] if l.text.strip())
    d["adjust"] = bool(re.match(r"adjust|change", act.get("←/→", "")) or re.search(r"←/→ to adjust|[◂◀].*[▸▶]", d["foot"]))
    d["more"] = bool(opts and (d["filter"] or re.search(r"\(\d+/\d+\)|\bmore\b|↓", d["foot"])))
    for o in opts:
        o.pop("_tone", None)
        o.pop("_n", None)
        o["label"] = re.sub(r"\s*[✔✓]$", "", o["label"])
        if _FREE.match(o["label"]):
            o["free"] = True
    enter = act.get("enter", act.get("enter/space", ""))
    last = next((o for o in reversed(opts) if not o.get("next")), None)
    cur = next((o for o in opts if o["cur"]), None)
    if last and cur is last and not d["across"] and not last.get("next") and re.match(r"submit$|confirm$|done$", enter) and ("ctrl+g" in act or who == "opencode" and not d["tabs"] or "Your answer" in d["foot"]):
        last["free"] = True
    if not opts:
        for b in d["body"]:
            if not b["code"] and re.search(r"^>(?: .*)?$", b["text"], re.M):  # a field between its name and an example
                b["text"] = re.sub(r"^>.*\n?", "", b["text"], flags=re.M).strip()
                d["input"] = True
    prompt = re.search(r"^\s*>\s?.*$", d["foot"], re.M) or any(re.fullmatch(r">.*", b["text"]) for b in d["body"][-1:])
    amend = bool(cur and _NO.match(cur["label"]) and (re.search(r"what to do differently$", cur["label"]) or "enter" not in act and "tab" not in act and who == "claude"))
    d["input"] = bool(d["input"] or amend or cur and cur.get("free") and who == "claude" and "enter" not in act or cur and cur.get("free") and re.match(r"submit$|confirm$|done$", enter) and enter != "write-in"
                      or enter.startswith("submit") and not d["tabs"] and (not opts or prompt or "Your answer" in d["foot"])
                      and not any(o["check"] is not None and not o.get("free") for o in opts))
    checks = any(o["check"] is not None for o in opts)
    nxt = next((i for i, o in enumerate(opts) if o.get("next")), None)
    if nxt is not None:
        d["go"] = {"pick": nxt, "label": opts[nxt]["label"]}
    elif checks and "submit" in enter:
        d["go"] = {"k": "Enter", "label": "Submit"}
    elif checks and act.get("⇆") == "tab":
        d["go"] = {"k": "Tab", "label": "Next"}
    elif not opts and enter and not d["input"]:
        d["go"] = {"k": "Enter", "label": enter.capitalize()}
    form = bool(d["tabs"]) and d["tabs"][-1]["label"] in ("Submit", "Confirm")
    d["turn"] = bool(d["tabs"]) and not form and "switch" in act.get("←/→", "")  # pages of a menu
    d["away"] = bool(opts) and "↓" in act and not any(k.startswith(("enter", "space")) for k in act)  # the list is reached with ↓ first
    if form and not d["tabs"][0]["on"] and re.search(r"switch|^tab$", act.get("←/→", "") + act.get("⇆", "")):
        d["back"] = "Left" if "←/→" in act else "BTab"
    elif act.get("←") == "back":
        d["back"] = "Left"
    d["toggle"] = "Space" if "toggle" in act.get("space", "") else "Enter"
    d["amend"] = act.get("tab", "").startswith("amend")
    d["hold"] = ""
    if opts and ("enter" in act and re.search(r"\bsave\b", enter) or any(re.search(r"this session|default", v) for k, v in h if not k.startswith(("enter", "esc")))):
        d["hold"] = enter.capitalize()  # the choice has several outcomes: pick first, then one of the buttons
        if d["hold"] == "Select":
            d["hold"] = "Use"
    for k, v in h:
        if k in _NAV or k.startswith(("enter", "space")) or k == "tab" and d["amend"] or _SKIP.match(k) or len(v) > 60:
            continue
        d["keys"].append({"k": _send(k), "label": re.sub(r"^only ", "Only ", v[:1].upper() + v[1:])})
    d["keys"].sort(key=lambda x: x["k"] == "Escape")
    d["options"] = opts
    m = re.search(r"(\S+\.md)\s+·", keyline.text) if who == "claude" and "ctrl+g" in act else None
    d["file"] = m[1].split("/")[-1].lstrip("…") if m else ""  # a plan: the screen only shows its beginning
    d["sig"] = _sig(d)
    d["text"] = "" if opts or d["input"] or d["go"] else text([*R, keyline])  # nothing to choose: shown as it is
    return d


def scrolled(ansi):
    """A window without room, scrolled away from its choices."""
    return any(_CUT.match(l.text) or "ctrl+end" in l.text.lower() for l in lines(ansi)[-4:])


def text(ansi):
    """The screen as plain text, without the empty margin."""
    ls = [l.text.rstrip() for l in (lines(ansi) if isinstance(ansi, str) else ansi)]
    while ls and not ls[0].strip():
        ls.pop(0)
    pad = min((len(x) - len(x.lstrip()) for x in ls if x.strip()), default=0)
    return "\n".join(x[pad:] for x in ls)
