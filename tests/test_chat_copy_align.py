"""The Chat view Copy button sits on the left of the message column, not centered."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css):
    """Yield (selector, declarations) for top-level style rules, skipping @-rules blocks."""
    i, n = 0, len(css)
    # drop comments
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    n = len(css)
    while i < n:
        start = i
        while i < n and css[i] not in "{;":
            i += 1
        if i >= n:
            break
        if css[i] == ";":
            i += 1
            continue
        head = css[start:i].strip()
        depth, j = 1, i + 1
        while j < n and depth:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        body = css[i + 1:j - 1]
        i = j
        if head.startswith("@"):
            if head.startswith(("@media",)) is False and "{" in body:
                yield from _rules(body)
            continue
        yield head, body


def _compound_matches(part, tag, classes):
    if any(ch in part for ch in ":#[]+~"):
        return None
    for token in re.findall(r"[*]|[A-Za-z][\w-]*|\.[\w-]+", part):
        if token == "*":
            continue
        if token.startswith("."):
            if token[1:] not in classes:
                return False
        elif token != tag:
            return False
    joined = "".join(re.findall(r"[*]|[A-Za-z][\w-]*|\.[\w-]+", part))
    if joined != part:
        return None
    return True


def _selector_matches(selector, chain):
    """chain: [(tag, classes), ...] from the element up to the root."""
    selector = selector.strip()
    if any(ch in selector for ch in ",:[]+~"):
        return False
    # parse into [(combinator_to_prev, compound), ...]
    tokens = re.findall(r">|[^\s>]+", selector)
    parts, comb = [], " "
    for tok in tokens:
        if tok == ">":
            comb = ">"
            continue
        parts.append((comb, tok))
        comb = " "
    parts[0] = (" ", parts[0][1])

    def match_from(idx, depth):
        if idx < 0:
            return True
        comb, compound = parts[idx]
        tag, classes = chain[depth]
        if not _compound_matches(compound, tag, classes):
            return False
        if idx == 0:
            return True
        if comb == ">":
            return depth + 1 < len(chain) and match_from(idx - 1, depth + 1)
        for up in range(depth + 1, len(chain)):
            if match_from(idx - 1, up):
                return True
        return False

    return match_from(len(parts) - 1, 0)


def _specificity(selector):
    ids = len(re.findall(r"#[\w-]+", selector))
    classes = len(re.findall(r"\.[\w-]+", selector))
    tags = len(re.findall(r"(?:^|[\s>])[A-Za-z][\w-]*", selector))
    return (ids, classes, tags)


def _margin_left(css, chain):
    matched = []
    for order, (head, body) in enumerate(_rules(css)):
        for sel in head.split(","):
            sel = sel.strip()
            if _selector_matches(sel, chain):
                matched.append((_specificity(sel), order, body))
    values = {}
    for _, _, body in sorted(matched):
        for decl in body.split(";"):
            if ":" not in decl:
                continue
            prop, val = [x.strip() for x in decl.split(":", 1)]
            val = val.replace("!important", "").strip()
            if prop == "margin":
                parts = val.split()
                if len(parts) == 1:
                    parts = parts * 4
                elif len(parts) == 2:
                    parts = [parts[0], parts[1], parts[0], parts[1]]
                elif len(parts) == 3:
                    parts = [parts[0], parts[1], parts[2], parts[1]]
                values["margin-top"], values["margin-right"], values["margin-bottom"], values["margin-left"] = parts[:4]
            elif prop in ("margin-left", "margin-inline-start"):
                values["margin-left"] = val
            elif prop == "margin-inline":
                values["margin-left"] = val.split()[0]
            elif prop in ("margin-top", "margin-right", "margin-bottom", "align-self", "width"):
                values[prop] = val
    return values.get("margin-left"), values


class ChatCopyAlign(unittest.TestCase):
    def test_copy_button_is_left_aligned(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        chain = [("button", {"cmc"}), ("div", {"msgs"}), ("div", {"tchat"})]
        left, values = _margin_left(style, chain)
        self.assertNotEqual(
            left, "auto",
            "the .tchat .msgs>.cmc Copy button inherits horizontal auto margins and is centered",
        )
        self.assertEqual(values.get("align-self"), "flex-start")


if __name__ == "__main__":
    unittest.main()
