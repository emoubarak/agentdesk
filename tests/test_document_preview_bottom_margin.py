"""Issue #18: document preview content needs bottom breathing room inside the modal."""
import os
import re
import unittest


class DocumentPreviewBottomMargin(unittest.TestCase):
    def test_fbody_has_bottom_padding(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "index.html"), encoding="utf-8") as f:
            html = f.read()

        self.assertRegex(html, r'<div\s+class="fbody"\s+id="fBody"></div>')
        match = re.search(r"(?:^|\})\s*\.fbody\s*\{([^}]*)\}", html)
        self.assertIsNotNone(match, ".fbody rule is defined")
        rule = match.group(1)
        padding_bottom = re.search(r"padding-bottom\s*:\s*(\d+(?:\.\d+)?)px", rule)
        self.assertIsNotNone(padding_bottom, ".fbody sets a bottom padding")
        self.assertGreater(float(padding_bottom.group(1)), 0)


if __name__ == "__main__":
    unittest.main()
