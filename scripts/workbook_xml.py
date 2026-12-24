"""Small SpreadsheetML writer for the price report. No formulas or network I/O."""

from dataclasses import dataclass
from decimal import Decimal
from math import ceil
import re
from unicodedata import east_asian_width
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZipFile

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml"
NS = {"xmlns": MAIN, "xmlns:r": REL}
WHITE, INK, NAVY, TEAL = "FFFFFF", "19334B", "102F4B", "10665F"
BLUE, SKY, MINT = "1456AC", "EAF2FB", "E6F5F3"
GREEN, RED, AMBER = "086141", "AD293D", "875006"

# Text colour, fill, point size, bold, alignment and number format.
STYLES = {
    "text": (INK, WHITE, 11, False, "left", 0),
    "title": (WHITE, NAVY, 15, True, "left", 0),
    "nav": (WHITE, TEAL, 11, True, "center", 0),
    "section": (WHITE, TEAL, 12, True, "left", 0),
    "header": (WHITE, NAVY, 11, True, "center", 0),
    "label": (NAVY, SKY, 10, True, "center", 0),
    "note": (INK, "F2F7FB", 11, False, "left", 0),
    "copy": (TEAL, MINT, 11, False, "left", 0),
    "strong": (NAVY, WHITE, 12, True, "center", 0),
    "count": (TEAL, MINT, 12, True, "center", 0),
    "link": (BLUE, "F3F8FF", 11, False, "center", 0),
    "good": (GREEN, "D8F5E6", 12, True, "center", 0),
    "bad": (RED, "FFE5E7", 12, True, "center", 0),
    "check": (AMBER, "FFF2CE", 11, True, "center", 0),
    "tier1": (WHITE, GREEN, 14, True, "center", 0),
    "tier2": ("674000", "FFE099", 14, True, "center", 0),
    "tier3": (RED, "FFE5E7", 14, True, "center", 0),
    "tier3_red": ("A10E25", "FFCDD2", 15, True, "center", 0),
    "muted": (INK, "EFF3F7", 11, False, "center", 0),
    "money": (NAVY, "F2F7FB", 11, True, "right", 164),
    "delta": (INK, WHITE, 11, False, "right", 165),
    "rate": (INK, WHITE, 11, False, "right", 166),
}
for suffix, color in (("-", GREEN), ("+", RED)):
    STYLES["delta" + suffix] = (color, WHITE, 11, True, "right", 165)
    STYLES["rate" + suffix] = (color, WHITE, 11, True, "right", 166)
    STYLES["precise" + suffix] = (color, WHITE, 11, True, "right", 167)
# Keep hyperlinks and number formats intact when shading an isolated offer.
for key in ("text", "money", "link", "muted", "delta", "rate"):
    color, _, size, bold, align, fmt = STYLES[key]
    STYLES["warning_" + key] = (color, "FFF2CE", size, bold, align, fmt)
STYLE_IDS = {key: str(i) for i, key in enumerate(STYLES)}


def styles():
    root = Element("styleSheet", xmlns=MAIN)
    formats = SubElement(root, "numFmts", count="4")
    for index, code in enumerate(("#,##0.00", "+#,##0.00;-#,##0.00;0.00",
                                  "+0.00%;-0.00%;0.00%", "+0.00######%;-0.00######%;0.00%"), 164):
        SubElement(formats, "numFmt", numFmtId=str(index), formatCode=code)
    fonts, fills = SubElement(root, "fonts"), SubElement(root, "fills")
    for pattern in ("none", "gray125"):
        SubElement(SubElement(fills, "fill"), "patternFill", patternType=pattern)
    borders = SubElement(root, "borders", count="2")
    SubElement(borders, "border")
    border = SubElement(borders, "border")
    for side in ("left", "right", "top", "bottom"):
        SubElement(SubElement(border, side, style="thin"), "color", rgb="FFDDE7EF")
    SubElement(SubElement(root, "cellStyleXfs", count="1"), "xf",
               numFmtId="0", fontId="0", fillId="0", borderId="0")
    xfs = SubElement(root, "cellXfs", count=str(len(STYLES)))
    fill_ids = {}
    for key, (color, bg, size, bold, align, fmt) in STYLES.items():
        font = SubElement(fonts, "font")
        SubElement(font, "name", val="Microsoft YaHei")
        if bold:
            SubElement(font, "b")
        if key in ("link", "nav", "warning_link"):
            SubElement(font, "u")
        SubElement(font, "color", rgb="FF" + color)
        SubElement(font, "sz", val=str(size))
        if bg not in fill_ids:
            fill_ids[bg] = str(len(fills))
            pattern = SubElement(SubElement(fills, "fill"), "patternFill", patternType="solid")
            SubElement(pattern, "fgColor", rgb="FF" + bg)
            SubElement(pattern, "bgColor", indexed="64")
        xf = SubElement(xfs, "xf", numFmtId=str(fmt), fontId=STYLE_IDS[key], fillId=fill_ids[bg],
                        borderId="1", xfId="0", applyNumberFormat="1", applyFont="1",
                        applyFill="1", applyBorder="1", applyAlignment="1")
        SubElement(xf, "alignment", horizontal=align, vertical="center",
                   wrapText="0" if fmt else "1")
    fonts.set("count", str(len(fonts)))
    fills.set("count", str(len(fills)))
    SubElement(SubElement(root, "cellStyles", count="1"), "cellStyle",
               name="Normal", xfId="0", builtinId="0")
    return root


def column(n):
    result = ""
    while n:
        n, remainder = divmod(n - 1, 26)
        result = chr(65 + remainder) + result
    return result


def validate_url(url):
    if not isinstance(url, str) or re.search(r'[\s\x00-\x1f\\<>"]', url):
        raise ValueError("链接必须为无空格的 HTTP(S) 地址")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("只允许不含登录凭据的 HTTP(S) 链接")
    return url


@dataclass(frozen=True)
class Cell:
    value: object
    style: str = "text"
    span: int = 1
    location: str = ""
    url: str = ""


def external(label, url):
    return Cell(label, "link", url=validate_url(url)) if url else Cell("—", "muted")


def jump(label, sheet, row, span=1, style="link"):
    return Cell(label, style, span, location=f"'{sheet}'!A{row}")


def relationships():
    return Element("Relationships", xmlns=PACKAGE + "/relationships")


class Sheet:
    """Rows are appended top down. Table filters include the final populated row."""

    def __init__(self, name, widths, frozen_rows=1, frozen_cols=0, color=TEAL):
        self.name, self.widths = name, widths
        self.root = Element("worksheet", NS)
        SubElement(SubElement(self.root, "sheetPr"), "tabColor", rgb="FF" + color)
        self.dimension = SubElement(self.root, "dimension")
        view = SubElement(SubElement(self.root, "sheetViews"), "sheetView",
                          workbookViewId="0", showGridLines="0", zoomScale="90")
        first = f"{column(frozen_cols + 1)}{frozen_rows + 1}"
        pane = "bottomRight" if frozen_cols else "bottomLeft"
        split = {"xSplit": str(frozen_cols)} if frozen_cols else {}
        SubElement(view, "pane", state="frozen", ySplit=str(frozen_rows), topLeftCell=first,
                   activePane=pane, **split)
        SubElement(view, "selection", pane=pane, activeCell=first, sqref=first)
        cols = SubElement(self.root, "cols")
        for i, width in enumerate(widths, 1):
            SubElement(cols, "col", min=str(i), max=str(i), width=str(width), customWidth="1")
        self.data = SubElement(self.root, "sheetData")
        self.filter_row = None
        self.merges = Element("mergeCells")
        self.links = Element("hyperlinks")
        self.rels = relationships()

    @property
    def next_row(self):
        return len(self.data) + 1

    def row(self, *values, height=30, style="text", warning=False):
        number, col = self.next_row, 1
        row = SubElement(self.data, "row", r=str(number), customHeight="1")
        for value in values:
            cell = value if isinstance(value, Cell) else Cell(value, style)
            ref = column(col) + str(number)
            end = col + cell.span - 1
            if cell.span > 1:
                SubElement(self.merges, "mergeCell", ref=f"{ref}:{column(end)}{number}")
            cell_style = "warning_" + cell.style if warning and cell.style != "check" else cell.style
            node = SubElement(row, "c", r=ref, s=STYLE_IDS[cell_style])
            if cell.location:
                SubElement(self.links, "hyperlink", ref=ref, location=cell.location)
            if cell.url:
                rid = f"rId{len(self.rels) + 1}"
                SubElement(self.links, "hyperlink", {"ref": ref, "r:id": rid})
                SubElement(self.rels, "Relationship", Id=rid, Type=REL + "/hyperlink",
                           Target=cell.url, TargetMode="External")
            if isinstance(cell.value, (Decimal, int)):
                node.set("t", "n")
                number_text = format(cell.value, "f") if isinstance(cell.value, Decimal) else str(cell.value)
                SubElement(node, "v").text = number_text
            elif cell.value is not None:
                text = str(cell.value).replace("\r\n", "\n").replace("\r", "\n")
                if len(text) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text):
                    raise ValueError(f"{self.name} {ref} 文本过长或包含无效 XML 字符")
                # Keep untrusted website text literal, including leading '='.
                node.set("t", "inlineStr")
                SubElement(SubElement(node, "is"), "t", {"xml:space": "preserve"}).text = text
                capacity = max(1, (sum(self.widths[col - 1:end]) - 3) * .87)
                lines = sum(max(1, ceil(sum(2 if east_asian_width(c) in "WF" else 1 for c in line)
                                        / capacity)) for line in text.split("\n"))
                height = max(height, 18 * lines + 9)
            col = end + 1
        if col - 1 != len(self.widths):
            raise ValueError(f"{self.name} 第 {number} 行列数不符")
        row.set("ht", str(min(409, height)))

    def finish(self):
        end = f"{column(len(self.widths))}{len(self.data)}"
        self.dimension.set("ref", "A1:" + end)
        if self.filter_row:
            SubElement(self.root, "autoFilter", ref=f"A{self.filter_row}:{end}")
        if len(self.merges):
            self.merges.set("count", str(len(self.merges)))
            self.root.append(self.merges)
        if len(self.links):
            self.root.append(self.links)
        SubElement(self.root, "pageMargins", left="0.25", right="0.25", top="0.5",
                   bottom="0.5", header="0.2", footer="0.2")
        SubElement(self.root, "pageSetup", orientation="landscape", paperSize="9")
        return self.root


def write_xlsx(output, sheets):
    types = Element("Types", xmlns=PACKAGE + "/content-types")
    SubElement(types, "Default", Extension="rels",
               ContentType="application/vnd.openxmlformats-package.relationships+xml")
    SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    root = relationships()
    SubElement(root, "Relationship", Id="rId1", Type=REL + "/officeDocument", Target="xl/workbook.xml")
    book, links = Element("workbook", NS), relationships()
    SubElement(SubElement(book, "bookViews"), "workbookView", activeTab="0")
    names = SubElement(book, "sheets")
    SubElement(links, "Relationship", Id="rStyles", Type=REL + "/styles", Target="styles.xml")
    files = {"[Content_Types].xml": types, "_rels/.rels": root, "xl/workbook.xml": book,
             "xl/_rels/workbook.xml.rels": links, "xl/styles.xml": styles()}
    for file, kind in (("workbook", "sheet.main"), ("styles", "styles")):
        SubElement(types, "Override", PartName=f"/xl/{file}.xml", ContentType=f"{MIME}.{kind}+xml")
    for i, sheet in enumerate(sheets, 1):
        path = f"worksheets/sheet{i}.xml"
        files["xl/" + path] = sheet.finish()
        if len(sheet.rels):
            files[f"xl/worksheets/_rels/sheet{i}.xml.rels"] = sheet.rels
        SubElement(types, "Override", PartName="/xl/" + path, ContentType=MIME + ".worksheet+xml")
        SubElement(names, "sheet", {"name": sheet.name, "sheetId": str(i), "r:id": f"rId{i}"})
        SubElement(links, "Relationship", Id=f"rId{i}", Type=REL + "/worksheet", Target=path)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path, xml in files.items():
            archive.writestr(path, tostring(xml, encoding="utf-8", xml_declaration=True))
