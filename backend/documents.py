import hashlib
import io
import re
from dataclasses import dataclass, replace
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PATENT_FIGURE = ROOT / "design/evidence/cn101590028b-fig2.png"
SAMPLE = ROOT / "3.0-立题目的与依据-20250925.docx"
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(frozen=True)
class Unit:
    code: str
    location: str
    text: str
    col_span: int = 1
    row_span: int = 1
    header: bool = False


def digest(data):
    return hashlib.sha256(data).hexdigest()


def paragraph(element):
    parts = []
    for n in element.iter():
        if n.tag == WORD + "t":
            parts.append(n.text or "")
        elif n.tag == WORD + "tab":
            parts.append("\t")
        elif n.tag in (WORD + "br", WORD + "cr"):
            parts.append("\n")
    return "".join(parts)


def read_units(name, data):
    if name.lower().endswith(".txt"):
        text = data.decode("utf-8-sig")
        return [
            Unit(f"P{i}", f"第 {i + 1} 行", s)
            for i, s in enumerate(text.splitlines())
            if s.strip()
        ]
    with ZipFile(io.BytesIO(data)) as archive:
        part = archive.getinfo("word/document.xml")
        if part.file_size > 50 * 1024 * 1024:
            raise ValueError("DOCX 正文超过 50 MiB")
        body = ElementTree.fromstring(archive.read(part)).find(WORD + "body")
        headers = []
        for entry in sorted(
            n for n in archive.namelist() if re.fullmatch(r"word/header\d+\.xml", n)
        ):
            for p in ElementTree.fromstring(archive.read(entry)).iter(WORD + "p"):
                text = paragraph(p)
                if text.strip():
                    headers.append(
                        Unit(
                            f"H{len(headers) + 1}",
                            f"页眉 · {entry.split('/')[-1]}",
                            text,
                        )
                    )
    if body is None:
        raise ValueError("DOCX 缺少正文")
    units = list(headers)
    table = 0
    heading = ""
    for i, element in enumerate(body):
        if element.tag == WORD + "p":
            text = paragraph(element)
            if text.strip():
                if re.match(r"^\d+(?:\.\d+)+\s+\S", text.strip()):
                    heading = text.strip()
                units.append(Unit(f"P{i}", heading or f"段落 P{i}", text))
        elif element.tag == WORD + "tbl":
            table += 1
            vertical = {}
            for r, row in enumerate(element.findall(WORD + "tr"), 1):
                previous, vertical = vertical, {}
                flag = row.find(WORD + "trPr/" + WORD + "tblHeader")
                header = flag is not None and flag.get(WORD + "val") not in (
                    "0",
                    "off",
                    "false",
                )
                before = row.find(WORD + "trPr/" + WORD + "gridBefore")
                c = 1 + (
                    int(before.get(WORD + "val", "0")) if before is not None else 0
                )
                for cell in row.findall(WORD + "tc"):
                    text = "\n".join(paragraph(p) for p in cell.iter(WORD + "p"))
                    span = cell.find(WORD + "tcPr/" + WORD + "gridSpan")
                    width = int(span.get(WORD + "val", "1")) if span is not None else 1
                    merge = cell.find(WORD + "tcPr/" + WORD + "vMerge")
                    if merge is not None:
                        if merge.get(WORD + "val") == "restart" and text.strip():
                            vertical[c] = len(units)
                        elif c in previous and not text.strip():
                            idx = vertical[c] = previous[c]
                            anchor = units[idx]
                            units[idx] = replace(anchor, row_span=anchor.row_span + 1)
                    if text.strip():
                        units.append(
                            Unit(
                                f"T{table}R{r}C{c}",
                                f"表 {table} · 第 {r} 行第 {c} 列",
                                text,
                                col_span=width,
                                header=header,
                            )
                        )
                    c += width
    return units
