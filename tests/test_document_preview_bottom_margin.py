"""Document preview modal: bottom padding keeps scrolled content off the modal edge (#18)."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rule(css, selector):
    m = re.search(r"(?m)^" + re.escape(selector) + r"\{([^}]*)\}", css)
    if not m:
        raise AssertionError(f"missing CSS rule for {selector}")
    return m.group(1)


def _bottom_padding(decls):
    m = re.search(r"padding-bottom\s*:\s*([0-9.]+)px", decls)
    if m:
        return float(m.group(1))
    m = re.search(r"(?<![-\w])padding\s*:\s*([^;]+)", decls)
    if m:
        parts = m.group(1).split()
        if len(parts) >= 3:
            m2 = re.match(r"([0-9.]+)px", parts[2])
            if m2:
                return float(m2.group(1))
        if len(parts) == 2:
            m2 = re.match(r"([0-9.]+)px", parts[0])
            if m2:
                return float(m2.group(1))
    return 0.0


class DocumentPreviewBottomMargin(unittest.TestCase):
    def test_preview_body_has_bottom_padding(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            css = f.read()
        decls = _rule(css, ".fbody")
        self.assertGreater(_bottom_padding(decls), 0, ".fbody must leave space below preview content")


if __name__ == "__main__":
    unittest.main()
