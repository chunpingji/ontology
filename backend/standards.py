"""Platform reference corpora. Source bytes and indexed units stay versioned together."""

import csv
import gzip
import io
import json
from zipfile import BadZipFile, ZipFile
import re
from threading import Lock
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET
from zlib import error as CompressionError

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from . import corpus, vocabulary
from .documents import ROOT, Unit, digest
from .store import database, now, pack, uid

router = APIRouter(prefix="/api/standards")
SOURCES = {
    "chp": ("中国药典", "人用药品", "国家药典委员会", "https://www.chp.org.cn/"),
    "cvp": ("中国兽药典", "兽用药品", "中国兽医药品监察所", "http://www.ivdc.org.cn/"),
    "cnterm": (
        "全国科技名词委规范术语",
        "通用科技名词",
        "全国科学技术名词审定委员会",
        "https://www.termonline.cn/",
    ),
    "edqm": (
        "EDQM Standard Terms",
        "制药标准",
        "欧洲药品质量管理局",
        "https://standardterms.edqm.eu/",
    ),
    "mesh": (
        "MeSH",
        "医学与药学",
        "美国国家医学图书馆",
        "https://www.nlm.nih.gov/databases/download/mesh.html",
    ),
    "agrovoc": (
        "AGROVOC",
        "农业与动物科学",
        "联合国粮农组织",
        "https://www.fao.org/agrovoc/releases",
    ),
}
META = """SELECT s.id,s.source,s.release,s.name,s.digest,s.created,s.units,s.edition,
    length(s.content) AS size,coalesce(e.entry_count,0) AS entries
    FROM standard_versions s LEFT JOIN lexicon_editions e ON e.id=s.edition """
FORMATS = ".txt,.docx,.pdf,.tsv,.csv"
PDF_LOCK = Lock()
HEADERS = {
    "term": ("term", "写法", "术语", "中文名", "名称", "label", "standard term"),
    "category": ("category", "分类", "类别", "语义类型", "类型", "class"),
    "pos": ("pos", "词性"),
    "code": ("code", "编码", "标准编码", "id", "uri", "descriptorui", "concept code"),
    "preferred": ("preferred", "首选名", "规范名", "preferred label", "preflabel"),
}


def require(value, detail, status=422):
    if not value:
        raise HTTPException(status, detail)


def upload_bytes(file):
    name = Path((file.filename or "").replace("\\", "/")).name.strip()
    data = file.file.read(128 * 1024 * 1024 + 1)
    require(data and len(data) <= 128 * 1024 * 1024, "请选择非空文件，最大 128 MiB")
    require(name and len(name) <= 255, "文件名无效")
    return name, data


def table(name, data):
    try:
        rows = csv.reader(
            io.StringIO(data.decode("utf-8-sig")),
            delimiter="," if name.lower().endswith(".csv") else "\t",
            strict=True,
        )
        columns = None
        for n, fields in enumerate(rows, 1):
            cells = [v.strip() for v in fields]
            if not any(cells) or cells[0].startswith("#"):
                continue
            if columns is None:
                head = [v.casefold() for v in cells]
                columns = {
                    key: head.index(alias)
                    for key, aliases in HEADERS.items()
                    for alias in aliases
                    if alias in head
                }
                if "term" in columns:
                    continue
                columns = {
                    "term": 0,
                    "category": 1,
                    "code": 2,
                    "preferred": 3,
                    "pos": 4,
                }
            word, category, pos, code, preferred = [
                cells[columns[k]] if k in columns and columns[k] < len(cells) else ""
                for k in HEADERS
            ]
            if category == "NOUN" and not pos:
                category, pos = "", "NOUN"
            require(
                word
                and len(word) <= 400
                and len(category) <= 100
                and pos in {"", "NOUN"}
                and len(code) <= 400
                and len(preferred) <= 400
                and not re.search(r"[\x00-\x1f]", "".join(cells)),
                f"第 {n} 行无效，请核对写法、分类、编码、首选名和词性",
            )
            yield [word, category, pos, code, preferred]
    except (UnicodeError, csv.Error) as exc:
        raise HTTPException(422, "请使用格式正确的 UTF-8 表格") from exc


def lexicon_rows(name, data, parser):
    """Parse a table or a term list with an optional code heading per group."""
    if parser["format"] == "table":
        yield from table(name, data)
        return
    require(parser["format"] == "terms", "未知的词表格式")
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeError as exc:
        raise HTTPException(422, "请使用 UTF-8 词表") from exc
    prefix = parser.get("code_prefix")
    code = preferred = ""
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            if prefix and line.startswith(prefix):
                code, preferred = line[1:].strip(), ""
            continue
        term, _, extra = line.partition("\t")
        require(
            term.strip()
            and len(term) <= 400
            and len(code) <= 400
            and not re.search(r"[\x00-\x1f]", term + code)
            and (extra in {"", "NOUN"} or extra.isdecimal()),
            f"第 {n} 行无效，请核对写法、词频或词性。多列表格请使用 CSV 或 TSV",
        )
        if code and not preferred:
            preferred = term
        yield [
            term,
            parser["category"],
            "NOUN" if extra == "NOUN" else "",
            code,
            preferred,
        ]


def xml_records(data, mesh):
    # No external entity resolver. Limit expanded size and reject internal declarations.
    raw = io.BytesIO(data)
    stream = gzip.GzipFile(fileobj=raw) if data[:2] == b"\x1f\x8b" else raw
    parser = ET.XMLPullParser(events=("start", "end"))
    total = 0
    root = None
    tail = b""
    while block := stream.read(256 * 1024):
        total += len(block)
        require(total <= 768 * 1024 * 1024, "XML 展开后超过 768 MiB")
        require(
            b"<!ENTITY" not in tail + block and b"\0" not in block,
            "请使用 UTF-8 XML，且不含自定义实体",
        )
        tail = block[-10:]
        parser.feed(block)
        for event, node in parser.read_events():
            if root is None:
                root = node
                expected = (
                    "DescriptorRecordSet"
                    if mesh
                    else "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF"
                )
                require(root.tag == expected, "XML 根节点与标准来源不匹配")
            if event != "end":
                continue
            if mesh and node.tag == "DescriptorRecord":
                code = node.findtext("DescriptorUI", "").strip()
                preferred = node.findtext("DescriptorName/String", "").strip()
                require(
                    re.fullmatch(r"D[0-9]+", code) and preferred,
                    "MeSH 记录缺少 DescriptorUI 或规范名",
                )
                forms = [preferred] + [
                    " ".join(s.text.split())
                    for s in node.iterfind("ConceptList/Concept/TermList/Term/String")
                    if s.text
                ]
                yield code, preferred, list(dict.fromkeys(forms))
                root.clear()
            elif not mesh and node.tag.rpartition("}")[2] in {"Concept", "Description"}:
                code = node.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about")
                labels = {}
                for x in node:
                    kind = x.tag.removeprefix("{http://www.w3.org/2004/02/skos/core#}")
                    lang = x.get(
                        "{http://www.w3.org/XML/1998/namespace}lang", ""
                    ).split("-")[0]
                    if (
                        code
                        and kind in {"prefLabel", "altLabel"}
                        and lang in {"zh", "en"}
                        and x.text
                        and x.text.strip()
                    ):
                        labels.setdefault(lang, []).append((kind, x.text.strip()))
                for lang, values in labels.items():
                    preferred = next((v for k, v in values if k == "prefLabel"), "")
                    if preferred:
                        yield (
                            code,
                            preferred,
                            list(dict.fromkeys([preferred] + [v for _, v in values])),
                        )
                root.clear()
    parser.close()


def agrovoc_nt(data):
    """Join the FAO Core SKOS-XL links with zh/en literal forms without loading the graph."""
    labels, links = {}, {}
    prefix = b"<http://aims.fao.org/aos/agrovoc/"
    xl = b"<http://www.w3.org/2008/05/skos-xl#"
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            members = [
                f for f in archive.infolist() if f.filename.lower().endswith(".nt")
            ]
            require(
                len(members) == 1 and members[0].file_size <= 1800 * 1024**2,
                "请提供包含一个 N-Triples 文件的 AGROVOC Core 压缩包",
            )
            with archive.open(members[0]) as stream:
                for raw in stream:
                    if xl not in raw or not raw.startswith(prefix):
                        continue
                    subject, predicate, value = raw.rstrip().split(b" ", 2)
                    if predicate == xl + b"literalForm>" and value.endswith(
                        (b"@zh .", b"@en .")
                    ):
                        labels[subject] = (value[-4:-2], json.loads(value[:-5]))
                    elif predicate in {
                        xl + b"prefLabel>",
                        xl + b"altLabel>",
                    } and subject.startswith(prefix + b"c_"):
                        if value.startswith((prefix + b"xl_en_", prefix + b"xl_zh_")):
                            links.setdefault(subject, []).append(
                                (predicate == xl + b"prefLabel>", value[:-2])
                            )
    except (
        BadZipFile,
        KeyError,
        ValueError,
        EOFError,
        OSError,
        RuntimeError,
        CompressionError,
    ) as exc:
        raise HTTPException(422, "无法读取 AGROVOC Core NT 压缩包") from exc
    for subject, refs in links.items():
        code = subject[1:-1].decode()
        langs = {}
        for preferred, identifier in refs:
            if identifier in labels:
                lang, word = labels[identifier]
                langs.setdefault(lang, []).append((preferred, word))
        for values in langs.values():
            pref = next((w for preferred, w in values if preferred), "")
            if pref:
                yield code, pref, list(dict.fromkeys([pref] + [w for _, w in values]))


def edqm_json(data):
    try:
        root = json.loads(data)
        require(
            root["resourceType"] == "CodeSystem"
            and root["url"] == "urn:oid:0.4.0.127.0.16.1.1.2.1",
            "请导入 EDQM Standard Terms CodeSystem JSON",
        )
        for item in root["concept"]:
            code, pref = item["code"], item["display"]
            require(
                isinstance(code, str) and isinstance(pref, str) and code and pref,
                "EDQM 编码或名称无效",
            )
            yield (
                code,
                pref,
                [pref]
                + [
                    r["value"]
                    for r in item.get("designation", [])
                    if r.get("language", "").split("-")[0] in {"en", "zh"}
                    and r.get("value") != pref
                ],
            )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "无法解析 EDQM CodeSystem JSON") from exc


def pdf_units(data):
    import pypdfium2 as pdf

    # PDFium calls must be serialized even when two different files are uploaded.
    units = []
    with PDF_LOCK:
        try:
            with pdf.PdfDocument(data) as doc:
                require(len(doc) <= 10000, "请分册导入 PDF，每册最多 10000 页")
                total = 0
                for i in range(len(doc)):
                    page = doc[i]
                    try:
                        text = (
                            page.get_textpage()
                            .get_text_bounded()
                            .replace("\r\n", "\n")
                            .strip()
                        )
                        total += len(text)
                        require(total <= 50000000, "PDF 正文过长，请分册导入")
                        if text:
                            units.append(
                                Unit(f"PDF{i + 1}", f"PDF 第 {i + 1} 页", text)
                            )
                    finally:
                        page.close()
        except pdf.PdfiumError as exc:
            raise HTTPException(422, "无法解析 PDF，请检查原件或加密状态") from exc
    require(units, "未提取到文本，请先为扫描件添加 OCR 文字层")
    return units


def parse(source, name, data):
    label = SOURCES[source][0]
    ext = Path(name).suffix.lower()
    rows, units = [], []
    if ext == ".pdf":
        units = pdf_units(data)
    elif ext in {".txt", ".docx"}:
        units, error = corpus.parse(name, data)
        require(not error, error)
    elif ext in {".tsv", ".csv"}:
        seen = set()
        for r in table(name, data):
            if source in ("edqm", "mesh", "agrovoc"):
                require(r[3], label + " 结构化数据必须包含标准编码")
            if tuple(r) in seen:
                continue
            seen.add(tuple(r))
            rows.append(r)
            units.append(
                Unit(
                    f"R{len(rows)}",
                    r[3] or f"记录 {len(rows)}",
                    " · ".join(dict.fromkeys(v for v in [r[0], r[4], r[1]] if v)),
                )
            )
    elif (
        (source in {"mesh", "agrovoc"} and ext in {".xml", ".gz", ".rdf"})
        or (source == "agrovoc" and ext == ".zip")
        or (source == "edqm" and ext == ".json")
    ):
        try:
            records = (
                agrovoc_nt(data)
                if ext == ".zip"
                else edqm_json(data)
                if ext == ".json"
                else xml_records(data, source == "mesh")
            )
            for code, pref, forms in records:
                units.append(Unit(f"R{len(units) + 1}", code, " · ".join(forms)))
                rows.extend([word, label, "", code, pref] for word in forms)
        except (ET.ParseError, EOFError, OSError, CompressionError, ValueError) as exc:
            raise HTTPException(422, "标准 XML 或压缩文件无法解析") from exc
    else:
        raise HTTPException(422, "文件格式与标准来源不匹配")
    require(units, "没有可索引的标准记录或原文")
    return units, rows


def ingest(source, release, name, data):
    if source not in SOURCES:
        raise KeyError("标准来源不存在")
    release = release.strip()
    require(release and len(release) <= 120, "请填写版本或分册")
    sha = digest(data)

    def existing(con):
        r = con.execute(META + " WHERE s.digest=?", (sha,)).fetchone()
        if r:
            require(r["source"] == source, "此原件已归入另一标准来源", 409)
            return dict(r, duplicate=True)
        require(
            not con.execute(
                "SELECT 1 FROM standard_versions WHERE source=? AND release=?",
                (source, release),
            ).fetchone(),
            "版本已存在，请填写新的版本或分册",
            409,
        )

    with database() as con:
        old = existing(con)
        if old:
            return old
    units, rows = parse(source, name, data)
    version = uid("SV")
    edition = None
    if rows:
        payload = pack(rows)
        checksum = digest(payload.encode())
    with database(True) as con:
        old = existing(con)
        if old:
            return old
        if rows:
            key = "std-" + source
            label, _, publisher, _ = SOURCES[source]
            con.execute(
                "INSERT OR IGNORE INTO lexicons VALUES(?,?,'standard',NULL,NULL,?)",
                (key, label, publisher),
            )
            edition = vocabulary.save_edition(
                con,
                key,
                len(rows),
                payload,
                checksum,
                dict(file=name, source=publisher, release=release, version=version),
            )
        con.execute(
            "INSERT INTO standard_versions VALUES(?,?,?,?,?,?,?,?,?)",
            (version, source, release, name, sha, now(), data, len(units), edition),
        )
        con.executemany(
            "INSERT INTO standard_units VALUES(?,?,?,?)",
            ((version, u.code, u.location, u.text) for u in units),
        )
        return dict(
            con.execute(META + " WHERE s.id=?", (version,)).fetchone(), duplicate=False
        )


def manifest():
    path = ROOT / "corpus" / "standards" / "manifest.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return []


def install_references(*, once=False):
    """Initialize available, checksum-pinned reference files once. Never fetch from the network."""
    with database() as con:
        if (
            once
            and con.execute(
                "SELECT 1 FROM migrations WHERE name='standard-references-v1'"
            ).fetchone()
        ):
            return []
        existing = {r[0] for r in con.execute("SELECT digest FROM standard_versions")}
    imported = []
    for item in manifest():
        if item["digest"] in existing:
            continue
        path = (ROOT / item["path"]).resolve()
        if not path.is_file():
            continue
        if not path.is_relative_to(ROOT):
            raise ValueError("标准文件必须在工作区内")
        data = path.read_bytes()
        if digest(data) != item["digest"]:
            raise ValueError(path.name + " 与标准来源清单的 SHA-256 不一致")
        imported.append(ingest(item["source"], item["release"], path.name, data))
    with database(True) as con:
        con.execute("INSERT OR IGNORE INTO migrations VALUES('standard-references-v1')")
    return imported


@router.get("")
def index():
    with database() as con:
        notes = {r["digest"]: r for r in manifest()}
        versions = []
        for row in con.execute(META + " ORDER BY s.rowid DESC"):
            ref = notes.get(row["digest"], {})
            versions.append(dict(row, note=ref.get("note", ""), url=ref.get("url")))
    return [
        dict(
            id=k,
            name=name,
            category=category,
            publisher=publisher,
            url=url,
            formats=FORMATS
            + (
                ",.xml,.gz"
                if k == "mesh"
                else ",.rdf,.xml,.gz,.zip"
                if k == "agrovoc"
                else ",.json"
                if k == "edqm"
                else ""
            ),
            versions=[r for r in versions if r["source"] == k],
        )
        for k, (name, category, publisher, url) in SOURCES.items()
    ]


@router.post("/{source}")
def upload(source: str, release: str = Form(...), file: UploadFile = File(...)):
    return ingest(source, release, *upload_bytes(file))


@router.get("/{version}/source")
def download(version: str):
    with database() as con:
        r = con.execute(
            "SELECT name,content FROM standard_versions WHERE id=?", (version,)
        ).fetchone()
        if not r:
            raise KeyError("标准原件不存在")
        return Response(
            r["content"],
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(r["name"])
            },
        )


@router.get("/{version}/units")
def units(
    version: str,
    q: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
):
    with database() as con:
        r = con.execute(
            "SELECT units FROM standard_versions WHERE id=?", (version,)
        ).fetchone()
        if not r:
            raise KeyError("标准版本不存在")
        where = " FROM standard_units WHERE version=?"
        args = [version]
        total = r[0]
        if q.strip():
            where += " AND instr(lower(location||' '||text),lower(?))>0"
            args.append(q.strip())
            total = con.execute("SELECT count(*)" + where, args).fetchone()[0]
        items = [
            dict(x)
            for x in con.execute(
                "SELECT code,location,text"
                + where
                + " ORDER BY rowid LIMIT ? OFFSET ?",
                (*args, page_size, (page - 1) * page_size),
            )
        ]
        return dict(items=items, total=total, page=page, page_size=page_size)
