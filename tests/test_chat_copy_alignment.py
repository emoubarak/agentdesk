"""Chat view: the Copy button sits on the left, not centered by its auto margins."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def style_rules(html):
    """Top-level CSS rules (selector, declarations), comments stripped."""
    css = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules, i, n = [], 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        selector = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        body = css[j + 1:k - 1]
        if not selector.startswith("@"):
            rules.append((selector, body))
        i = k
    return rules


def match_compound(compound, classes):
    if compound == "*":
        return True
    parts = [p for p in compound.split(".") if p]
    if compound.startswith("."):
        return all(p in classes for p in parts)
    return False


def matches(selector, chain):
    """chain: classes of the elements from the root down to the target."""
    tokens = re.findall(r"[>]|[^\s>]+", selector.strip())
    parts = []  # (combinator to previous, compound)
    comb = None
    for t in tokens:
        if t == ">":
            comb = ">"
        else:
            parts.append((comb if comb else (" " if parts else None), t))
            comb = None
    if not parts:
        return False

    def walk(idx, ci):
        if idx < 0:
            return True
        if ci < 0 or not match_compound(parts[idx][1], chain[ci]):
            return False
        if idx == 0:
            return True
        if parts[idx][0] == ">":
            return walk(idx - 1, ci - 1)
        return any(walk(idx - 1, c) for c in range(ci - 1, -1, -1))

    return walk(len(parts) - 1, len(chain) - 1)


def specificity(selector):
    classes = len(re.findall(r"\.[A-Za-z0-9_-]+", selector))
    elements = len(re.findall(r"(?<![.#\w-])[A-Za-z][A-Za-z0-9-]*", selector))
    return classes, elements


def computed_margin_left(html):
    # <div class="tchat"><div class="cl"><div class="msgs"><button class="cmc">
    chain = [{"tchat"}, {"cl"}, {"msgs"}, {"cmc"}]
    props = {}
    order = 0
    for selector_group, body in style_rules(html):
        for selector in selector_group.split(","):
            selector = selector.strip()
            if not matches(selector, chain):
                continue
            order += 1
            spec = specificity(selector)
            declarations = {}
            for decl in body.split(";"):
                if ":" not in decl:
                    continue
                name, value = decl.split(":", 1)
                declarations[name.strip().lower()] = value.strip().lower()
            if "margin" in declarations:
                vals = declarations["margin"].split()
                ml = vals[3] if len(vals) == 4 else vals[1] if len(vals) >= 2 else vals[0]
                declarations["margin-left"] = ml
            if "margin-left" in declarations:
                key = spec + (order,)
                if "margin-left" not in props or key >= props["margin-left"][0]:
                    props["margin-left"] = (key, declarations["margin-left"])
    return props["margin-left"][1] if "margin-left" in props else ""


class ChatCopyButtonAlignment(unittest.TestCase):
    def test_copy_button_is_left_aligned(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        margin_left = computed_margin_left(html)
        self.assertNotEqual(margin_left, "auto", "the Copy button is centered by auto left/right margins")
        self.assertIn(margin_left, ("0", "0px"))


if __name__ == "__main__":
    unittest.main()
