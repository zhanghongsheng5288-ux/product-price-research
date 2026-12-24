#!/usr/bin/env python3
"""Inspect local XLSX cell values without Excel, formatting or recalculation."""

import argparse
import json
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


def relationship_path(folder, target):
    # Some exporters use Windows separators even for ZIP-root-relative targets.
    target = target.replace("\\", "/")
    return posixpath.normpath(posixpath.join(folder, target)).lstrip("/")


def workbook_parts(book):
    """Resolve sheet IDs in workbook order, including ZIP-root-relative targets."""
    main = "xl/workbook.xml"
    if "_rels/.rels" in book.namelist():
        for link in ET.fromstring(book.read("_rels/.rels")):
            if (link.get("Type", "").endswith("/officeDocument")
                    and link.get("TargetMode") != "External"):
                main = relationship_path("", link.attrib["Target"])
                break
    folder, name = posixpath.split(main)
    workbook = ET.fromstring(book.read(main))
    relations = ET.fromstring(book.read(posixpath.join(folder, "_rels", name + ".rels")))
    targets = {}
    strings_path = posixpath.join(folder, "sharedStrings.xml")
    for relation in relations:
        if relation.get("TargetMode") == "External":
            continue
        target = relationship_path(folder, relation.attrib["Target"])
        kind = relation.get("Type", "").rsplit("/", 1)[-1]
        if kind == "sharedStrings":
            strings_path = target
        elif kind in ("worksheet", ""):
            targets[relation.attrib["Id"]] = target

    sheets = []
    for sheet in workbook.findall("{*}sheets/{*}sheet"):
        # The relationship namespace differs between Strict and Transitional XLSX.
        rel_id = next((v for k, v in sheet.items() if k.rsplit("}", 1)[-1] == "id"), None)
        if rel_id in targets:
            sheets.append((sheet.attrib["name"], targets[rel_id]))
    if not sheets:
        raise ValueError("no readable worksheets found")
    return sheets, strings_path


def string_text(item):
    # Include text runs, excluding phonetic annotations in rPh elements.
    parts = item.findall("{*}t") + item.findall("{*}r/{*}t")
    return "".join(part.text or "" for part in parts)


def shared_strings(book, path):
    if path not in book.namelist():
        return []
    strings = []
    with book.open(path) as source:
        for _, item in ET.iterparse(source):
            if item.tag.rsplit("}", 1)[-1] == "si":
                strings.append(string_text(item))
                item.clear()
    return strings


def cell_value(cell, strings):
    kind = cell.get("t")
    if kind == "inlineStr":
        inline = cell.find("{*}is")
        return string_text(inline) if inline is not None else ""
    # Keep the original decimal text, including trailing zeroes.
    value = cell.findtext("{*}v")
    if not value:
        return None if cell.find("{*}f") is not None else ""
    if kind == "s":
        index = int(value)
        if not 0 <= index < len(strings):
            raise ValueError(f"invalid shared string index {index}")
        return strings[index]
    return value


def next_column(column):
    """Infer an omitted cell reference from the preceding column, including Z to AA."""
    prefix = column.rstrip("Z")
    last = chr(ord(prefix[-1]) + 1) if prefix else "A"
    return prefix[:-1] + last + "A" * (len(column) - len(prefix))


def read_rows(book, path, strings, search, max_rows):
    rows = []
    number = 0
    with book.open(path) as source:
        for _, row in ET.iterparse(source):
            if row.tag.rsplit("}", 1)[-1] != "row":
                continue
            number = int(row.get("r", number + 1))
            column = ""
            cells = {}
            for cell in row.findall("{*}c"):
                address = cell.get("r")
                if address:
                    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", address)
                    if not match:
                        raise ValueError(f"invalid cell address {address}")
                    column = match[1]
                    if row.get("r") is None:
                        number = int(match[2])
                else:
                    column = next_column(column)
                    address = f"{column}{number}"
                value = cell_value(cell, strings)
                if value != "":
                    cells[address] = value
            row.clear()
            if not cells or (search and not any(search in (v or "").casefold() for v in cells.values())):
                continue
            rows.append({"row": number, "cells": cells})
            if len(rows) == max_rows:
                break
    return rows


def inspect_workbook(args):
    with ZipFile(args.file) as book:
        sheets, path = workbook_parts(book)
        selected = list(enumerate(sheets, 1))
        if args.sheet is not None:
            by_name = [entry for entry in selected if entry[1][0] == args.sheet]
            selected = by_name or [entry for entry in selected if str(entry[0]) == args.sheet]
            if not selected:
                raise ValueError(f"unknown worksheet {args.sheet!r}, use --list-sheets")
        if not args.list_sheets:
            strings = shared_strings(book, path)
        results = []
        for index, (name, target) in selected:
            sheet = {"index": index, "name": name}
            if not args.list_sheets:
                sheet["rows"] = read_rows(book, target, strings, args.search.casefold(), args.max_rows)
            results.append(sheet)
        return {"sheets": results}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="local .xlsx file")
    parser.add_argument("--list-sheets", action="store_true", help="list worksheet names and indices only")
    parser.add_argument("--sheet", help="exact name or 1-based index (default: all sheets)")
    parser.add_argument("--max-rows", type=int, help="maximum matching nonempty rows per sheet")
    parser.add_argument("--search", default="", help="case-insensitive substring of a cell value")
    parser.add_argument("--json", action="store_true", help="emit JSON with values keyed by cell address")
    args = parser.parse_args()
    if args.max_rows is not None and args.max_rows < 1:
        parser.error("--max-rows must be positive")
    try:
        result = inspect_workbook(args)
    except (BadZipFile, OSError, KeyError, ET.ParseError, ValueError, RuntimeError) as error:
        parser.error(str(error))

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return
    for sheet in result["sheets"]:
        print(f'[{sheet["index"]}] {sheet["name"]}')
        for row in sheet.get("rows", []):
            print("\t".join(f"{key}={json.dumps(value, ensure_ascii=False)}"
                            for key, value in row["cells"].items()))


if __name__ == "__main__":
    main()
