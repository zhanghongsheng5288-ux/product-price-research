"""Inspect the generated OOXML directly, without opening URLs or using Excel."""

from copy import deepcopy
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/build_price_workbook.py"
EXAMPLE = ROOT / "examples/synthetic-workbook.json"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RID = f"{{{REL}}}id"
HOME, CONTACTS, DETAILS, ACCESS = SHEETS = ("调研结论", "待询价名单", "平台价格明细", "访问与受阻记录")


class WorkbookLinkTests(unittest.TestCase):
    def test_single_product(self):
        self.check_workbook(EXAMPLE)

    def test_published_example_matches_the_builder(self):
        # ZIP creation times may differ. Compare the actual workbook contents.
        rebuilt = self.build(EXAMPLE)
        with ZipFile(EXAMPLE.with_suffix(".xlsx")) as archive:
            self.assertEqual(set(archive.namelist()), set(rebuilt))
            for path, part in rebuilt.items():
                with self.subTest(part=path):
                    self.assertEqual(ET.tostring(ET.fromstring(archive.read(path))), ET.tostring(part))

    def test_two_products_with_the_same_suppliers(self):
        report = json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))
        second = deepcopy(report["products"][0])
        second.update(product="虚构星绒栅乙型", quantity=75, factory_price="265")
        report["products"].append(second)
        with TemporaryDirectory(dir=ROOT / "tests") as folder:
            source = Path(folder) / "two.json"
            source.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
            self.check_workbook(source)

    def test_links_in_market_only_and_inclusive_groups(self):
        report = json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))
        market = report["products"][0]
        market["factory_price"] = None
        market.pop("factory_tax_inclusive_price", None)
        report["products"].append(dict(market, quantity=75, factory_tax_inclusive_price=100))
        with TemporaryDirectory(dir=ROOT / "tests") as folder:
            source = Path(folder) / "modes.json"
            source.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
            self.check_workbook(source)

    def build(self, source):
        with TemporaryDirectory(dir=ROOT / "tests") as folder:
            output = Path(folder) / "report.xlsx"
            run = subprocess.run(
                [sys.executable, "-B", "-S", SCRIPT, source, "--output", output],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            with ZipFile(output) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(len(archive.namelist()), len(set(archive.namelist())))
                parts = {path: ET.fromstring(archive.read(path)) for path in archive.namelist()
                         if path.endswith((".xml", ".rels"))}
        self.assertIn("[Content_Types].xml", parts)
        return parts

    def relationships(self, parts, owner, kind):
        folder, name = posixpath.split(owner)
        path = posixpath.join(folder, "_rels", name + ".rels")
        targets = {}
        for rel in parts.get(path, ()):
            if rel.get("Type") != f"{REL}/{kind}":
                continue
            key, target = rel.attrib["Id"], rel.attrib["Target"]
            self.assertNotIn(key, targets)
            if kind == "hyperlink":
                self.assertEqual(rel.get("TargetMode"), "External")
                self.assertRegex(target, r"^https?://[^/\s]+")
            else:
                self.assertEqual(rel.get("TargetMode", "Internal"), "Internal")
                target = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
                self.assertIn(target, parts)
            targets[key] = target
        return targets

    def check_workbook(self, source):
        products = json.loads(source.read_text(encoding="utf-8-sig"))["products"]
        parts = self.build(source)
        main, = self.relationships(parts, "", "officeDocument").values()
        styles, = self.relationships(parts, main, "styles").values()
        formats = parts[styles].find(S + "cellXfs")
        custom = {int(n.attrib["numFmtId"]) for n in parts[styles].iter(S + "numFmt")}
        for fmt in formats:
            number = int(fmt.get("numFmtId", "0"))
            self.assertTrue(number in range(164) or number in custom)
            for kind in ("font", "fill", "border"):
                index = int(fmt.get(kind + "Id", "0"))
                self.assertIn(index, range(len(parts[styles].find(S + kind + "s"))))
        view = parts[main].find(f"{S}bookViews/{S}workbookView")
        self.assertEqual(view.get("activeTab"), "0")
        sheets = parts[main].find(S + "sheets")
        self.assertEqual(tuple(s.get("name") for s in sheets), SHEETS)
        paths = self.relationships(parts, main, "worksheet")
        cells, rows, internal, external = {}, {}, {}, {}
        for sheet in sheets:
            name, path = sheet.attrib["name"], paths[sheet.attrib[RID]]
            page = parts[path]
            for tag in ("f", "dataValidations", "dataValidation"):
                self.assertIsNone(page.find(f".//{{*}}{tag}"), (name, tag))
            view = page.find(f"{S}sheetViews/{S}sheetView")
            self.assertEqual(view.get("zoomScale"), "90")
            pane = view.find(S + "pane")
            self.assertEqual(pane.get("state"), "frozen", name)
            self.assertEqual(pane.get("topLeftCell"), "A2" if name == HOME else "D3")
            cells[name] = {}
            for cell in page.iter(S + "c"):
                self.assertIn(int(cell.get("s", "0")), range(len(formats)))
                cells[name][cell.attrib["r"]] = "".join(cell.itertext())
            rows[name] = self.filtered_rows(page, cells[name], name, len(products) > 1)
            urls = self.relationships(parts, path, "hyperlink")
            internal[name], external[name] = {}, {}
            for link in page.findall(f"{S}hyperlinks/{S}hyperlink"):
                ref = link.attrib["ref"]
                self.assertTrue(cells[name].get(ref), (name, ref))
                self.assertNotIn(ref, internal[name])
                self.assertNotIn(ref, external[name])
                if RID in link.attrib:
                    external[name][ref] = urls[link.attrib[RID]]
                else:
                    location = link.attrib["location"]
                    self.assertRegex(location, r"^'[^']+'![A-Z]+[1-9]\d*$")
                    dest, address = location.split("!")
                    internal[name][ref] = (dest.strip("'"), address)
        self.check_jumps(cells, rows, internal, external)
        self.check_urls(products, cells, rows, external)

    def filtered_rows(self, page, cells, name, multiple):
        ref = page.find(S + "autoFilter").attrib["ref"]
        self.assertRegex(ref, r"^A\d+:[A-Z]\d+$")
        start, end = ref.split(":")
        header, last = int(start[1:]), int(end[1:])
        self.assertGreater(last, header)
        self.assertEqual(last, max(int(r.attrib["r"]) for r in page.iter(S + "row")))
        columns = sorted(key[0] for key, value in cells.items()
                         if value and key[1:] == str(header))
        self.assertEqual(columns, [chr(i) for i in range(ord("A"), ord(end[0]) + 1)])
        size = {HOME: 8, CONTACTS: 17, DETAILS: 20, ACCESS: 6}[name]
        self.assertEqual(len(columns), size + (multiple and name != HOME))
        if name == HOME or multiple:
            self.assertEqual(cells[columns[-1] + str(header)], "产品与采购量")
        if name != HOME:
            self.assertEqual(header, 2)
        return range(header + 1, last + 1)

    def check_jumps(self, cells, rows, links, external):
        for sheet, jumps in links.items():
            for ref, (dest, address) in jumps.items():
                self.assertTrue(cells[dest].get(address), (sheet, ref, dest, address))
        for ref, name in zip(("F1", "G1", "H1"), (CONTACTS, DETAILS, ACCESS)):
            self.assertEqual(cells[HOME][ref], name)
            self.assertEqual(links[HOME][ref], (name, "A2"))
            self.assertEqual(links[name]["A1"], (HOME, "A1"))
        for row in rows[HOME]:
            name, address = links[HOME][f"G{row}"]
            self.assertEqual(name, ACCESS)
            self.assertEqual(cells[ACCESS][address], cells[HOME][f"A{row}"])
            self.assertEqual(links[ACCESS]["F" + address[1:]], links[HOME][f"H{row}"])
            if "G2" in cells[ACCESS]:
                self.assertEqual(cells[ACCESS]["G" + address[1:]], cells[HOME][f"H{row}"])
        for ref, (sheet, address) in links[HOME].items():
            if ref.startswith("A") and sheet == CONTACTS:
                # Benchmark and minimum names must lead to the displayed business.
                self.assertEqual(cells[HOME][ref], cells[CONTACTS]["E" + address[1:]])
                detail = "H" + ref[1:]
                if detail in links[HOME]:
                    self.assertEqual(links[HOME][detail], links[CONTACTS]["O" + address[1:]])

        def target(sheet, ref, dest):
            name, address = links[sheet][ref]
            self.assertEqual(name, dest)
            self.assertEqual(address[0], "A")
            self.assertIn(int(address[1:]), rows[dest])
            self.assertEqual(cells[sheet][ref], cells[dest][address])
            return address[1:]

        for row in rows[CONTACTS]:
            detail = target(CONTACTS, f"O{row}", DETAILS)
            self.assertEqual(links[DETAILS][f"Q{detail}"], (CONTACTS, f"A{row}"))
            self.assertEqual(external[CONTACTS][f"K{row}"], external[DETAILS][f"R{detail}"])
        for row in rows[DETAILS]:
            target(DETAILS, f"Q{row}", CONTACTS)
        highlights = [ref[1:] for ref, value in cells[HOME].items()
                      if ref.startswith("G") and re.fullmatch(r"Q\d+", value)]
        self.assertTrue(highlights)
        for row in highlights:
            contact = target(HOME, f"G{row}", CONTACTS)
            detail = target(HOME, f"H{row}", DETAILS)
            self.assertEqual(links[DETAILS][f"Q{detail}"], (CONTACTS, f"A{contact}"))

    def check_urls(self, products, cells, rows, links):
        quotes = [quote for product in products for quote in product["quotes"]]

        def optional(sheet, ref):
            if cells[sheet][ref] == "—":
                self.assertNotIn(ref, links[sheet])
                return None
            return links[sheet][ref]

        actual = [(links[DETAILS][f"R{row}"], optional(DETAILS, f"S{row}"))
                  for row in rows[DETAILS]]
        self.assertCountEqual(actual, [(q["url"], q.get("supplier_url")) for q in quotes])
        evidence = {(q["url"], q.get("evidence_url")) for q in quotes}
        for row in rows[CONTACTS]:
            pair = links[CONTACTS][f"K{row}"], optional(CONTACTS, f"N{row}")
            self.assertIn(pair, evidence)
        visits = {visit["url"] for product in products for visit in product["visits"]}
        self.assertTrue(visits.issubset(links[ACCESS].values()))


if __name__ == "__main__":
    unittest.main()
