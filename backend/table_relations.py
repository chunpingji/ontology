"""Read table coordinates and explicit Word merges without synthesizing cell text."""

import re
from collections import defaultdict

from .quantities import measurements
from .relations import MEASURE, UNIT, meaningful

CELL = re.compile(r"(T\d+)R(\d+)C(\d+)")
NAME = re.compile(
    r"(?:药物|药品|产品|项目|制剂|商品|化合物|实体|成分|试验|通用)?(?:名称|名)|"
    r"药物|药品|产品|品种|主体|实体|name|product|drug|compound",
    re.IGNORECASE,
)
INDEX = re.compile(r"序号|行号|编号|序列|序|no\.?|index|id|#", re.IGNORECASE)
PROPERTY = re.compile(
    r"属性|参数|指标|项目|特性|property|attribute|parameter", re.IGNORECASE
)
FIELD = re.compile(
    r"化学名|英文名|汉语拼音|分子式|分子量|剂型|规格|适应证|活性成分|给药途径"
)
FEATURE = re.compile(r"适应证|功能|适用范围|特性|特点|症状|靶标|适用对象")
HEADER_UNIT = re.compile(rf"[(（\[]\s*({UNIT})\s*[)）\]]$", re.IGNORECASE)
MARKS = {"√": "肯定", "✓": "肯定", "✔": "肯定", "×": "否定", "✗": "否定", "✘": "否定"}


def _label(unit):
    return unit.text.strip() if unit else ""


def _named(text):
    return (
        meaningful(text)
        and len(text) <= 64
        and not re.fullmatch(r"[A-Za-z]|CN|US|EP|WO|[一二三四五六七八九十百]+", text)
        and not re.search(r"[<>≤≥。；;！？!?\n]", text)
    )


def _quantity(value, header):
    measure = MEASURE.fullmatch(value)
    if not measure:
        return None
    if measure[2]:
        return value
    # Only a numeric magnitude with an explicit unit can be a measurement.
    unit = HEADER_UNIT.search(header)
    if unit and re.fullmatch(r"[<>≤≥±~约+-]?\s*\d+(?:\.\d+)?", value):
        return value + " " + unit[1]
    return None


def _layout(cells):
    # Only expand onto coordinates actually present in the document. Neither
    # gridBefore nor a plain empty cell implies inheritance from a neighbour.
    rows = defaultdict(dict)
    columns = sorted({c for r, c in cells})
    depth = 1
    for (r, c), u in cells.items():
        if u.header:
            depth = max(depth, r)
        if r == 1:
            depth = max(depth, u.row_span, 2 if u.col_span > 1 else 1)
        for row in range(r, r + u.row_span):
            rows[row][c] = u
        if u.col_span > 1 and r <= depth:
            for col in columns:
                if c < col < c + u.col_span:
                    rows[r][col] = u
    headers = {
        c: list(dict.fromkeys(rows[r][c] for r in range(1, depth + 1) if c in rows[r]))
        for c in columns
    }
    return headers, [rows[r] for r in sorted(rows) if r > depth]


def _tables(by_cell):
    tables = defaultdict(dict)
    for code, (unit, _) in by_cell.items():
        if match := CELL.fullmatch(code):
            table, r, c = match.groups()
            tables[table][int(r), int(c)] = unit
    return tables


def _cite(document, evidence, u):
    key = f"{document}/{u.code}"
    evidence[key] = dict(
        document=document, unit=u.code, location=u.location, text=u.text
    )
    return key


def register_codes(document, version, units, by_cell, nodes, evidence, mentions):
    """Reserve name sequences in a local namespace before evaluating properties.

    A lone letter or a regular series in an arbitrary column is insufficient.
    Keep the physical cell, so an explicit merge never multiplies a mention.
    """
    captions = {}
    previous = None
    for u in units:
        match = CELL.fullmatch(u.code)
        if (
            match
            and previous
            and previous.code.startswith("P")
            and re.match(r"^\s*(?:表|Table)\s*\d+", previous.text, re.IGNORECASE)
        ):
            captions[match[1]] = previous
        previous = u

    codes = {}
    for table, cells in _tables(by_cell).items():
        headers, rows = _layout(cells)
        caption = captions.get(table)

        def register(sequence, role, table=table, caption=caption):
            sequence = [(u, path) for u, path in sequence if u is not None]
            labels = [_label(u) for u, _ in sequence]
            if len(set(labels)) < 2 or not all(
                re.fullmatch("[A-Z]", s) for s in labels
            ):
                return
            for (u, path), value in zip(sequence, labels):
                if u.code in codes:
                    continue
                eid = _cite(document, evidence, u)
                context = [_cite(document, evidence, h) for h in path if h != u]
                if caption:
                    context.insert(0, _cite(document, evidence, caption))
                start = u.text.index(value)
                mid = f"{eid}/{start}-{start + 1}"
                nid = f"{version or document}/{table}/{value}"
                nodes.setdefault(
                    nid,
                    dict(
                        id=nid,
                        name=value,
                        type=role,
                        type_id=None,
                        concept=None,
                        scope=table,
                        display_name=f"{value} · {table}",
                    ),
                )
                item = dict(
                    id=mid,
                    node=nid,
                    document=document,
                    unit=u.code,
                    start=start,
                    end=start + 1,
                    text=value,
                    original=u.text,
                    concept=None,
                    choices=[],
                    context=context,
                    local_code=True,
                    role=role,
                )
                by_cell[u.code][1].append(item)
                mentions.append(item)
                codes[u.code] = item

        for c, path in headers.items():
            if not path:
                continue
            title = _label(path[-1])
            if not (
                NAME.fullmatch(title)
                or title in {"活性成分", "活性组分", "药物代号", "产品代号"}
            ):
                continue
            title_context = title + " " + _label(caption)
            role = (
                "成分代号"
                if re.search("成分|组分", title)
                else "药物代号"
                if re.search("药物|药品|drug", title_context, re.IGNORECASE)
                else "产品代号"
                if re.search("产品|制剂|product", title_context, re.IGNORECASE)
                else "文档代号"
            )
            register([(row.get(c), path) for row in rows], role)

        # A transposed name header identifies its siblings, not the values
        # underneath them (e.g. single-letter spellings in a pinyin row).
        first = headers.get(1, [])
        if (
            first
            and NAME.fullmatch(_label(first[-1]))
            and sum(bool(FIELD.fullmatch(_label(row.get(1)))) for row in rows) >= 2
        ):
            register(
                [(p[-1], first) for c, p in headers.items() if c > 1 and p], "文档代号"
            )
        groups = [
            (p[-1], p[:-1])
            for p in headers.values()
            if len(p) > 1
            and re.search(r"(?:产品|制剂|products?)$", _label(p[-2]), re.IGNORECASE)
        ]
        register(groups, "产品代号")
    return codes


def extract(document, by_cell, nodes, evidence, relations, observations, *, codes=None):
    tables = _tables(by_cell)
    enhanced = codes is not None
    codes = codes or {}

    def cite(u):
        return _cite(document, evidence, u)

    def exact(u):
        return next((m for m in by_cell[u.code][1] if m["text"] == _label(u)), None)

    def node(u, mention, quantity=None):
        if mention:
            return mention["node"]
        key = cite(u)
        nodes[key] = dict(
            id=key, name=quantity or _label(u), type="表格单元", concept=None
        )
        return key

    for cells in tables.values():
        headers, rows = _layout(cells)
        # Group membership is supported by the headers alone. The generated
        # label has no verbatim predicate span and cannot seed a phrase mapping.
        for path in headers.values():
            code = codes.get(path[-1].code) if len(path) > 1 else None
            if not code or code["role"] != "产品代号":
                continue
            parent = path[-2]
            group = _label(parent)
            if not re.search(r"拟开发|在研|上市", group):
                continue
            relations.append(
                dict(
                    subject=code["node"],
                    subject_mention=code["id"],
                    predicate="产品状态",
                    predicate_source="structure",
                    object=node(parent, None),
                    evidence=cite(path[-1]),
                    context=code["context"],
                    polarity="肯定",
                    modality="表格陈述",
                )
            )
        leaf = {c: _label(path[-1]) for c, path in headers.items() if path}
        first = leaf.get(1, "")
        # Prefer a named entity column to a serial number or a merged category.
        key = next((c for c, name in leaf.items() if NAME.fullmatch(name)), 1)
        transposed = PROPERTY.fullmatch(first) or (
            NAME.fullmatch(first)
            and sum(bool(FIELD.fullmatch(_label(row.get(1)))) for row in rows) >= 2
        )
        if transposed or FEATURE.fullmatch(first):
            key = 1
        for row in rows:
            anchor = row.get(key)
            if not anchor:
                continue
            for c, value in sorted(row.items()):
                path = headers[c]
                if c == key or not path or INDEX.fullmatch(leaf[c]):
                    continue
                raw = _label(value)
                mark = MARKS.get(raw)
                if not mark and not (meaningful(raw) or MEASURE.fullmatch(raw)):
                    continue
                keys = headers.get(key, [])
                context = list(dict.fromkeys([anchor, *keys, *path]))
                subject, obj = anchor, value
                predicate = " · ".join(_label(u) for u in path)
                predicate_cells = path
                reason = None
                if mark:
                    # A mark is evidence for a Boolean comparison, never an entity.
                    subject, obj, predicate = path[-1], anchor, first
                    predicate_cells = keys
                    if not FEATURE.fullmatch(first):
                        reason = "对比项含义不明确"
                elif transposed:
                    subject, predicate = path[-1], _label(anchor)
                    predicate_cells = [anchor]
                elif any(not _named(_label(h)) for h in path):
                    reason = "列标题不明确"

                s, o = exact(subject), exact(obj)
                quantity = _quantity(_label(obj), predicate) if not mark else None
                measures = measurements(obj.text) if enhanced and not mark else []
                if not reason and (
                    (subject.code not in codes and not _named(_label(subject)))
                    or INDEX.fullmatch(leaf.get(key, ""))
                    or (
                        "公告" in first
                        and "号" in first
                        and not re.search(r"\d{4}", _label(subject))
                    )
                ):
                    reason = "主体缺少明确名称"
                if not reason and (
                    not _named(predicate)
                    or value.col_span > 1
                    or not (
                        _named(_label(obj)) or quantity or measures or obj.code in codes
                    )
                ):
                    reason = "属性或取值需结合上下文"
                if not reason and any(
                    m and m["choices"] and not m["concept"] for m in (s, o)
                ):
                    reason = "实体待消歧"
                if not reason and (
                    _label(subject) == _label(obj)
                    or (s and o and s["node"] == o["node"])
                ):
                    reason = "主宾相同"

                if reason:
                    observations.append(
                        dict(
                            evidence=cite(value),
                            row_headers=[cite(u) for u in [*keys, anchor]],
                            column_headers=[cite(u) for u in path],
                            reason=reason,
                        )
                    )
                    continue
                relation = dict(
                    subject=node(subject, s),
                    predicate=predicate,
                    object=node(obj, o, quantity),
                    evidence=cite(value),
                    context=[cite(u) for u in context],
                    polarity=mark or "肯定",
                    modality="表格陈述",
                )
                if enhanced:
                    relation["predicate_source"] = "header"
                    relation["predicate_evidence"] = [cite(h) for h in predicate_cells]
                    if measures:
                        relation["measurements"] = measures
                    if subject.code in codes:
                        relation["context"] = list(
                            dict.fromkeys(
                                [*codes[subject.code]["context"], *relation["context"]]
                            )
                        )
                if s:
                    relation["subject_mention"] = s["id"]
                if o:
                    relation["object_mention"] = o["id"]
                relations.append(relation)
