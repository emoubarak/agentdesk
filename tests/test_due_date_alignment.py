"""Ticket modal: the Due date input matches the height and typography of the picker fields beside it."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css, media=""):
    """Yield (media, selector list, declarations), descending into @media blocks."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    i, n = 0, len(css)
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
            if head.startswith("@media"):
                yield from _rules(body, head)
            continue
        decls = {}
        for decl in body.split(";"):
            if ":" in decl:
                prop, val = [x.strip() for x in decl.split(":", 1)]
                decls[prop] = val.replace("!important", "").strip()
        yield media, [s.strip() for s in head.split(",")], decls


def _decls(rules, selector, media=""):
    out = {}
    for m, sels, decls in rules:
        if m == media and selector in sels:
            out.update(decls)
    return out


def _box_height(decls):
    return decls.get("height") or decls.get("min-height")


class DueDateAlignment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        cls.rules = list(_rules(style))

    def test_due_date_input_matches_picker_height(self):
        pick = _decls(self.rules, "dialog .pick")
        due = _decls(self.rules, "#iDue")
        self.assertEqual(pick.get("min-height"), "34px")
        self.assertTrue(due, "no #iDue rule to align the Due date field with the other fields")
        self.assertEqual(_box_height(due), pick.get("min-height"),
                         "Due date input is not the same height as the picker fields")
        self.assertEqual(due.get("min-height", _box_height(due)), pick.get("min-height"))

    def test_due_date_input_matches_picker_typography_and_padding(self):
        pick = _decls(self.rules, ".pick")
        due = _decls(self.rules, "#iDue")
        self.assertTrue(due, "no #iDue rule to align the Due date field with the other fields")
        self.assertEqual(due.get("font-size"), pick.get("font-size"),
                         "Due date text size differs from the picker fields")
        self.assertEqual(due.get("font-weight"), pick.get("font-weight"),
                         "Due date text weight differs from the picker fields")
        padding = due.get("padding", "").split()
        self.assertTrue(padding and padding[0] == "0",
                        f"Due date input has vertical padding that makes it taller: {due.get('padding')!r}")

    def test_due_date_label_aligns_with_other_labels(self):
        three_label = _decls(self.rules, ".three label")
        dialog_label = _decls(self.rules, "dialog label")
        self.assertEqual(three_label.get("margin-top"), "12px")
        self.assertTrue(dialog_label.get("margin", "").startswith("12px"))
        for media, sels, decls in self.rules:
            for sel in sels:
                if "iDue" in sel and "margin" in " ".join(decls):
                    self.fail(f"due date selector {sel!r} changes label margin: {decls}")


if __name__ == "__main__":
    unittest.main()
