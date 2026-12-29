"""Document and archive previews used by the /api/file-preview endpoint."""
import io, os, shutil, sys, tarfile, tempfile, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import preview  # noqa: E402


def _zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


class Preview(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def path(self, name):
        return os.path.join(self.d, name)

    def test_docx_markdown(self):
        p = self.path("doc.docx")
        _zip(p, {"word/document.xml": (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>'
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Title</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Hello</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '</w:body></w:document>')})
        r = preview.extract(p)
        self.assertEqual(r["kind"], "markdown")
        self.assertIn("# Title", r["text"])
        self.assertIn("Hello", r["text"])
        self.assertIn("| A | B |", r["text"])

    def test_odt_markdown(self):
        p = self.path("doc.odt")
        _zip(p, {"content.xml": (
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
            '<office:body><office:text>'
            '<text:h text:outline-level="2">Section</text:h>'
            '<text:p>Body text</text:p>'
            '</office:text></office:body></office:document-content>')})
        r = preview.extract(p)
        self.assertEqual(r["kind"], "markdown")
        self.assertIn("## Section", r["text"])
        self.assertIn("Body text", r["text"])

    def test_pptx_markdown(self):
        p = self.path("slides.pptx")
        _zip(p, {
            "ppt/slides/slide2.xml": '<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><p:cSld><p:spTree><p:sp>'
                                     '<p:txBody><a:p><a:r><a:t>Second</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
            "ppt/slides/slide1.xml": '<p:sld xmlns:p="urn:p" xmlns:a="urn:a"><p:cSld><p:spTree><p:sp>'
                                     '<p:txBody><a:p><a:r><a:t>First</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
        })
        r = preview.extract(p)
        self.assertEqual(r["kind"], "markdown")
        self.assertIn("## Slide 1", r["text"])
        self.assertLess(r["text"].index("First"), r["text"].index("Second"))

    def test_odp_markdown(self):
        p = self.path("slides.odp")
        _zip(p, {"content.xml": (
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
            'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0">'
            '<office:body><office:presentation><draw:page><draw:frame><draw:text-box>'
            '<text:p>Slide one</text:p></draw:text-box></draw:frame></draw:page>'
            '</office:presentation></office:body></office:document-content>')})
        r = preview.extract(p)
        self.assertEqual(r["kind"], "markdown")
        self.assertIn("## Slide 1", r["text"])
        self.assertIn("Slide one", r["text"])

    def test_xlsx_sheets(self):
        p = self.path("book.xlsx")
        _zip(p, {
            "xl/workbook.xml": '<workbook xmlns:r="urn:r"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/sharedStrings.xml": '<sst><si><t>Name</t></si><si><t>Value</t></si></sst>',
            "xl/worksheets/sheet1.xml": (
                '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                '<row r="2"><c r="A2"><v>42</v></c></row></sheetData></worksheet>'),
        })
        r = preview.extract(p)
        self.assertEqual(r["kind"], "sheets")
        self.assertEqual(r["sheets"][0]["name"], "Data")
        self.assertEqual(r["sheets"][0]["rows"][0], ["Name", "Value"])
        self.assertEqual(r["sheets"][0]["rows"][1], ["42"])

    def test_ods_sheets(self):
        p = self.path("book.ods")
        _zip(p, {"content.xml": (
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
            '<office:body><office:spreadsheet>'
            '<table:table table:name="Sheet A"><table:table-row>'
            '<table:table-cell><text:p>X</text:p></table:table-cell>'
            '<table:table-cell><text:p>1</text:p></table:table-cell>'
            '</table:table-row></table:table>'
            '</office:spreadsheet></office:body></office:document-content>')})
        r = preview.extract(p)
        self.assertEqual(r["kind"], "sheets")
        self.assertEqual(r["sheets"][0]["name"], "Sheet A")
        self.assertEqual(r["sheets"][0]["rows"], [["X", "1"]])

    def test_archives(self):
        zp = self.path("a.zip")
        _zip(zp, {"dir/file.txt": b"hello"})
        r = preview.extract(zp)
        self.assertEqual(r["kind"], "archive")
        self.assertEqual([e["name"] for e in r["entries"]], ["dir/file.txt"])
        self.assertFalse(r["entries"][0]["dir"])
        self.assertEqual(r["entries"][0]["size"], 5)

        tp = self.path("a.tar")
        with tarfile.open(tp, "w") as t:
            data = b"abc"
            info = tarfile.TarInfo("one.txt")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        r = preview.extract(tp)
        self.assertEqual(r["kind"], "archive")
        self.assertEqual(r["entries"][0]["name"], "one.txt")
        self.assertEqual(r["entries"][0]["size"], 3)

    def test_unsupported_and_missing(self):
        p = self.path("note.txt")
        open(p, "w").write("plain")
        self.assertIsNone(preview.extract(p))
        self.assertIsNone(preview.extract(self.path("missing.docx")))


if __name__ == "__main__":
    unittest.main()
