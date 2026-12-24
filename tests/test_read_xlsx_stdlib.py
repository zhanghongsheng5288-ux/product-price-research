"""Exercise the XLSX reader with fictional data and no spreadsheet libraries."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "scripts" / "read_xlsx_stdlib.py"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def make_workbook(path):
    with ZipFile(path, "w", ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", f"""
            <Types xmlns="{PACKAGE}/content-types">
              <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
              <Default Extension="xml" ContentType="application/xml"/>
              <Override PartName="/xl/workbook.xml" ContentType="{MIME}.sheet.main+xml"/>
              <Override PartName="/xl/worksheets/sheet7.xml" ContentType="{MIME}.worksheet+xml"/>
              <Override PartName="/xl/worksheets/sheet3.xml" ContentType="{MIME}.worksheet+xml"/>
              <Override PartName="/xl/sharedStrings.xml" ContentType="{MIME}.sharedStrings+xml"/>
            </Types>""")
        book.writestr("_rels/.rels", f"""
            <Relationships xmlns="{PACKAGE}/relationships">
              <Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/>
            </Relationships>""")
        book.writestr("xl/workbook.xml", f"""
            <workbook xmlns="{MAIN}" xmlns:r="{REL}">
              <sheets>
                <sheet name="虚构报价" sheetId="7" r:id="rId9"/>
                <sheet name="虚构备选" sheetId="3" r:id="rId2"/>
              </sheets>
            </workbook>""")
        book.writestr("xl/_rels/workbook.xml.rels", f"""
            <Relationships xmlns="{PACKAGE}/relationships">
              <Relationship Id="rId2" Type="{REL}/worksheet" Target="/xl/worksheets/sheet3.xml"/>
              <Relationship Id="rId9" Type="{REL}/worksheet" Target="worksheets/sheet7.xml"/>
              <Relationship Id="rId4" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>
            </Relationships>""")
        book.writestr("xl/sharedStrings.xml", f"""
            <sst xmlns="{MAIN}">
              <si><t>虚构雾铃商社</t></si>
              <si><r><t>虚构型号</t></r><r><t>WFX-07</t></r><rPh sb="0" eb="1"><t>注音</t></rPh></si>
            </sst>""")
        book.writestr("xl/worksheets/sheet7.xml", f"""
            <worksheet xmlns="{MAIN}"><sheetData>
              <row r="1">
                <c r="A1" t="s"><v>0</v></c>
                <c r="D1" t="inlineStr"><is><t>虚构单价</t></is></c>
              </row>
              <row r="2"><c r="O2"/></row>
              <row r="4">
                <c r="A4" t="s"><v>1</v></c>
                <c r="O4" t="n"><v>27.30</v></c>
                <c r="P4"><f>O4+1</f><v>28.30</v></c>
                <c r="Q4"><f>O4+2</f><v/></c>
              </row>
              <row r="6">
                <c r="A6" t="inlineStr"><is><t>虚构型号WFX-08</t></is></c>
                <c r="O6"><v>31.75</v></c>
              </row>
            </sheetData></worksheet>""")
        book.writestr("xl/worksheets/sheet3.xml", f"""
            <worksheet xmlns="{MAIN}"><sheetData>
              <row r="8">
                <c r="Z8" t="inlineStr"><is><r><t>虚构型号</t></r><r><t>WFX-09</t></r></is></c>
                <c><v>32.10</v></c>
              </row>
            </sheetData></worksheet>""")


class XlsxReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        cls.addClassCleanup(folder.cleanup)
        cls.book = Path(folder.name) / "虚构报价.xlsx"
        make_workbook(cls.book)

    def run_reader(self, *args, check=True, book=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", "-S", str(READER), str(book or self.book), *args],
            capture_output=True, text=True, encoding="utf-8", check=check,
        )

    def read_json(self, *args):
        return json.loads(self.run_reader(*args, "--json").stdout)["sheets"]

    def test_list_follows_workbook_order(self):
        self.assertEqual(self.read_json("--list-sheets"), [
            {"index": 1, "name": "虚构报价"},
            {"index": 2, "name": "虚构备选"},
        ])
        self.assertEqual(self.run_reader("--list-sheets").stdout.splitlines(),
                         ["[1] 虚构报价", "[2] 虚构备选"])

    def test_sparse_columns_and_formula_caches(self):
        sheets = self.read_json("--sheet", "虚构报价", "--max-rows", "50")
        self.assertEqual(len(sheets), 1)
        self.assertEqual(sheets[0]["rows"], [
            {"row": 1, "cells": {"A1": "虚构雾铃商社", "D1": "虚构单价"}},
            {"row": 4, "cells": {
                "A4": "虚构型号WFX-07", "O4": "27.30", "P4": "28.30", "Q4": None,
            }},
            {"row": 6, "cells": {"A6": "虚构型号WFX-08", "O6": "31.75"}},
        ])

    def test_index_and_implicit_column_after_z(self):
        sheets = self.read_json("--sheet", "2")
        self.assertEqual(len(sheets), 1)
        self.assertEqual(sheets[0]["name"], "虚构备选")
        self.assertEqual(sheets[0]["rows"], [
            {"row": 8, "cells": {"Z8": "虚构型号WFX-09", "AA8": "32.10"}},
        ])

    def test_workbook_target_from_package_relationships(self):
        moved = self.book.with_name("虚构新布局.xlsx")
        with ZipFile(self.book) as src, ZipFile(moved, "w") as dest:
            for name in src.namelist():
                content = src.read(name)
                if name.endswith((".xml", ".rels")):
                    content = content.replace(b"xl/", b"parts/")
                dest.writestr(name.replace("xl/", "parts/"), content)
        run = self.run_reader("--search", "虚构型号", "--json", book=moved)
        first, second = json.loads(run.stdout)["sheets"]
        self.assertEqual(first["rows"][0]["cells"]["A4"], "虚构型号WFX-07")
        self.assertEqual(second["rows"][0]["cells"]["AA8"], "32.10")

    def test_windows_relationship_targets(self):
        windows_book = self.book.with_name("虚构反斜杠.xlsx")
        with ZipFile(self.book) as src, ZipFile(windows_book, "w") as dest:
            for name in src.namelist():
                content = src.read(name)
                if name == "_rels/.rels":
                    content = content.replace(b"xl/workbook.xml", br"xl\workbook.xml")
                elif name == "xl/_rels/workbook.xml.rels":
                    content = content.replace(b"worksheets/sheet7.xml", br"worksheets\sheet7.xml")
                    content = content.replace(b"/xl/worksheets/sheet3.xml", br"\xl\worksheets\sheet3.xml")
                    content = content.replace(b"sharedStrings.xml", br".\sharedStrings.xml")
                dest.writestr(name, content)
        run = self.run_reader("--json", book=windows_book)
        self.assertEqual(json.loads(run.stdout)["sheets"], self.read_json())

    def test_filter_before_limit_per_sheet(self):
        first, second = self.read_json("--search", "wfx", "--max-rows", "1")
        self.assertEqual([row["row"] for row in first["rows"]], [4])
        self.assertEqual([row["row"] for row in second["rows"]], [8])
        self.assertEqual(first["rows"][0]["cells"]["O4"], "27.30")
        self.assertEqual(self.read_json("--sheet", "1", "--search", "无此型号")[0]["rows"], [])

    def test_plain_text_preserves_coordinates(self):
        text = self.run_reader("--search", "28.30").stdout
        self.assertIn('A4="虚构型号WFX-07"', text)
        self.assertIn('O4="27.30"', text)
        self.assertIn("Q4=null", text)
        self.assertNotIn("WFX-08", text)

    def test_invalid_selection_or_limit(self):
        for args in [("--sheet", "不存在"), ("--sheet", "0"), ("--max-rows", "0")]:
            with self.subTest(args=args):
                process = self.run_reader(*args, check=False)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(process.stdout, "")
                self.assertNotIn("Traceback", process.stderr)


if __name__ == "__main__":
    unittest.main()
