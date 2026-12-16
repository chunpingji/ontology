"""Conservative, document-local interpretation of v3 prose.

No lookup of the nearest product elsewhere in a file. A short reference can
use a unique name declaration only in the same or immediately following sentence.
"""

import re
from collections import defaultdict

from .open_recovery import CLAUSE, CONDITIONAL, PROPERTY, SENTENCE, _proposal
from .open_relations import append_proposals
from .quantities import AMOUNT, amount
from .relation_candidates import fragment
from .relations import is_question

DESIGN = re.compile(
    r"(?:因此|故|随后)?(?P<s>我司|本公司|申请人|研发团队|本企业)"
    r"(?P<mod>拟|计划|可能|准备|未|不|将会)?"
    r"(?P<p>将(?:产品的?)?剂型(?:设计|确定|选择)为)"
    r"(?P<o>(?:外用|口服|局部|经皮|复方|缓释|兽用)?(?:滴剂|喷剂|片剂|注射液|胶囊|散剂|颗粒剂|软膏|溶液|乳剂|浇泼剂))"
)
PERIOD = re.compile(
    r"(?P<s>本品|该产品|该制剂|(?:该类|同类|市售|上市|常见|现有)?(?:制剂|产品|药品|药物)|"
    r"(?:产品|制剂|药物)[A-Za-z甲乙丙丁0-9]+|[\u3400-\u9fff]{2,12}(?:研究|试验))的?"
    r"(?P<p>(?:给药周期|给药间隔|实验周期|试验周期|观察期|研究周期|疗程)"
    r"(?P<freq>通常|一般|多|大多|均)?(?:为|是|长达))"
)
RESULT = re.compile(
    r"(?P<scope>所有|全部|各项|本次|\d+种|\d+项)?"
    r"(?P<s>[\u3400-\u9fffA-Za-z-]{2,18}(?:试验|检测|检查))"
    r"(?P<p>(?:的?结果)?(?:均|皆|均显)?(?:为|呈|是))"
    r"(?P<o>(?:阴性|阳性|弱阳性|强阳性)(?:结果)?)"
)
LEGAL = re.compile(
    r"(?P<s>(?:(?:我司|本公司|申请人)(?:拟)?(?:开发|研制|申报)的)?(?:本品|该产品|该制剂)|"
    r"(?:产品|制剂|药物)[A-Za-z甲乙丙丁0-9]+)"
    r"(?P<mod>可能不|可能|并不|并未|未|不)?(?P<p>涉及)"
    r"(?P<o>(?:专利)?侵权(?:问题|风险)|行政保护问题|知识产权纠纷)"
)
ASSESS = re.compile(
    r"(?P<s>我司|本公司|申请人)(?P<mod>拟|计划|已|未)?(?P<p>进行(?:了)?|开展(?:了)?)(?P<o>药效评价|安全性评价|毒性研究|稳定性研究)"
)
DEVELOP = re.compile(
    r"(?:因此|故)?(?P<s>我司|本公司|本企业|申请人|研发团队)(?P<mod>计划|拟|准备|可能|已|未|不)?"
    r"(?P<p>研发|开发|研制)(?P<count>一种|一款)?"
    r"(?P<o>(?:新|复方|单方|外用|口服|兽用|[A-Za-z0-9甲乙丙丁-]){1,12}(?:制剂|滴剂|片剂|药物|产品|胶囊|喷剂))"
)
PURPOSE = re.compile(
    r"[，,]\s*(?P<p>用于治疗|用于预防)(?P<o>[\u3400-\u9fffA-Za-z]{1,20}(?:感染|病|炎|症|综合征))(?=[，,。；;！!\n]|$)"
)
ENUMERATION = re.compile(
    r"(?P<scope>研究较多的|常见的|常用的|主要的|常用|常见|主要)"
    r"(?P<s>剂型|给药途径|类型|类别|品种|材料|设备|症状|临床表现)"
    r"(?P<p>有|包括)(?P<items>[A-Za-z\u3400-\u9fff]{2,16}(?:、[A-Za-z\u3400-\u9fff]{2,16}){1,15}?)等?"
)
UNSUPPORTED = re.compile(
    r"(?:未|无|没有|尚无|缺乏|未发现)(?:相关|充分|明确|任何)?(?:证据|依据|资料|研究)"
)
CATALOG = re.compile(
    r"(?P<s>[\u3400-\u9fffA-Za-z]{2,20}?)(?P<scope>主要)?(?P<p>包括|包含)"
    r"(?P<items>[\u3400-\u9fffA-Za-z、]{5,180}?)等?"
)
JOIN = re.compile(r"、|以及|和|与")
DOMINANT = re.compile(
    r"(?P<time>目前|当前|此前|现阶段)?(?P<s>[\u3400-\u9fff]{2,20}?)"
    r"(?P<p>(?:仍然|仍|主要)?以)(?P<o>[\u3400-\u9fffA-Za-z]{2,16})(?P<tail>为主)"
)
FOLLOW_UP = re.compile(
    r"[，,](?P<p>引起|导致|造成)(?P<o>[\u3400-\u9fff]{2,16})(?=[，,。；;！!\n]|$)"
)
AMBIGUOUS_VALUE = re.compile(
    r"或|任选|可能|疑似|暂定|未|待确认|不详|没有|未知|计划|拟|假定|如果|仅当|尚无|且|除外"
)
INVALID = re.compile(
    r"不|未|无|并非|可能|计划|拟|疑似|若|如果|建议|没有|尚|假设|并且|以及|或者|应当|可否|待定|未知|缺失"
)
DECLARATION = re.compile(
    r"(?:通用名称|产品名称|药品名称|制剂名称|本品名称)\s*[：:]\s*"
    r"(?P<name>[A-Za-z0-9\u3400-\u9fff_-]{2,28})[。.]?"
)
REFERENCE = re.compile(r"(?:本品|该产品|该制剂)")
SPEAKER = re.compile(r"我司|本公司|本企业")
QUOTED = re.compile(r'[「」『』“”"]')
SCOPE_PREFIX = re.compile(r"(?:犬猫|宠物|犬|猫|牛|羊|禽|猪)?(?:常见|主要|常用|典型)的")
METRIC = re.compile(
    r"[\u3400-\u9fff]{1,6}(?:度|率|值|量|系数|转速|流速|速度|功率)|转速|流速"
)


def named_list(text, match):
    """Recover bounded noun lists. A shared head is one argument, never a Cartesian product."""
    from jieba.posseg import cut

    subject = match["s"]
    if (
        INVALID.search(subject)
        or re.search(
            r"^(?:本品|其|该|上述|若|当|在|对|从|如)|分别|如下|才能|以及|既|需要|必须|包含|包括|病原$|病原体$",
            subject,
        )
        or (
            JOIN.search(subject)
            and not subject.endswith(
                (
                    "名称",
                    "参数",
                    "分类",
                    "标准",
                    "规格",
                    "清单",
                    "信息",
                    "指标",
                    "特征",
                    "种类",
                )
            )
        )
    ):
        return []
    a, b = match.span("items")
    links = list(JOIN.finditer(text, a, b))
    if not 1 <= len(links) < 32 or any(s[0] != "、" for s in links[:-1]):
        return []
    spans = []
    for join in [*links, None]:
        end = join.start() if join else b
        word = text[a:end]
        if (
            not 2 <= len(word) <= 16
            or INVALID.search(word)
            or AMBIGUOUS_VALUE.search(word)
            or re.search(
                r"以及|用于|需要|包括|导致|含有|引起|可以|产生|发生|通过|是否|的|和|等|分别|同时",
                word,
            )
        ):
            return []
        spans.append((a, end))
        if join:
            a = join.end()
    # Reject bare actions, adverbials and clauses on either side.
    prefix = SCOPE_PREFIX.match(subject)
    start = match.start("s") + (prefix.end() if prefix else 0)
    subject = text[start : match.end("s")]
    if len(subject) < 2:
        return []
    for raw in [subject, *(text[x:y] for x, y in spans)]:
        parts = list(cut(raw))
        comparative = re.fullmatch(
            r"(?:相对|比)[\u3400-\u9fff]{1,6}(?:度|率|值|量|系数)", raw
        )
        if (
            not parts
            or len(parts) > 9
            or not (
                parts[-1].flag.startswith("n")
                or parts[-1].flag in ("eng", "j", "l", "vn")
                or len(parts) == 1
                and METRIC.fullmatch(raw)
            )
            or any(
                t.flag in {"d", "p", "u", "ul", "r", "m"}
                for t in (parts[1:] if comparative else parts)
            )
        ):
            return []
    q = [fragment(text, match.span("scope"))] if match["scope"] else []
    if prefix:
        q.insert(0, fragment(text, (match.start("s"), start)))
    return [
        _proposal(
            text,
            (start, match.end("s")),
            match.span("p"),
            o,
            "",
            "并列名词校验",
            qualifiers=q,
        )
        for o in spans
    ]


def supplement(text, trace, proposals, guided):
    """Use whole-clause patterns. Preserve both frequency and quantified values."""
    additions = []
    for s, _, r in proposals:
        if (
            r.get("source") != "介词宾语"
            or r["polarity"] != "肯定"
            or r["modality"] != "陈述"
        ):
            continue
        follow = FOLLOW_UP.match(text, r["predicate_end"])
        if (
            follow
            and not INVALID.search(follow["o"])
            and not any(p[2]["predicate_start"] == follow.start("p") for p in proposals)
            and not any(item["predicate_start"] == follow.start("p") for item in guided)
        ):
            trace.record(
                "causal_chain",
                "后续结果可能由前一事件整体引起，需核对因果主体",
                follow.span("p"),
                s,
                follow.span("o"),
                status="pending",
                source="后续因果",
                polarity="肯定",
                modality="陈述",
                inherited=True,
                qualifiers=[fragment(text, (s[0], r["predicate_end"]))],
            )
    for sentence in SENTENCE.finditer(text):
        if is_question(sentence[0]):
            continue
        for clause in CLAUSE.finditer(text, *sentence.span()):
            lo, hi = clause.span()
            lo += len(clause[0]) - len(clause[0].lstrip())
            hi -= len(clause[0]) - len(clause[0].rstrip())
            m = CATALOG.fullmatch(text, lo, hi)
            if (
                m
                and not any(
                    r["predicate_start"] <= m.start("p") < r["predicate_end"]
                    for r in guided
                )
                and not any(
                    r["predicate_start"] < m.start("p") < r["predicate_end"]
                    for _, _, r in proposals
                )
            ):
                coordinated = named_list(text, m)
                if coordinated:
                    additions.extend(coordinated)
                    continue
            m = ENUMERATION.fullmatch(text, lo, hi)
            if m:
                stop = hi - int(text[hi - 1] == "等")
                items = list(
                    re.compile(r"[^、]+").finditer(text, m.start("items"), stop)
                )
                if not any(
                    INVALID.search(i[0])
                    or re.search("的|包括|包含|含有|然后|已经|用于|导致|引起|等", i[0])
                    for i in items
                ):
                    for item in items:
                        additions.append(
                            _proposal(
                                text,
                                m.span("s"),
                                m.span("p"),
                                item.span(),
                                "",
                                "限定枚举",
                                qualifiers=[fragment(text, m.span("scope"))],
                            )
                        )
                continue
            m = DOMINANT.fullmatch(text, lo, hi)
            if (
                m
                and not INVALID.search(m[0])
                and not re.search(
                    "将|应|或|如|可|由|该|本品|必须|需要|指出|认为|预计", m[0]
                )
            ):
                q = [fragment(text, m.span(k)) for k in ("time", "tail") if m[k]]
                additions.append(
                    _proposal(
                        text,
                        m.span("s"),
                        m.span("p"),
                        m.span("o"),
                        "",
                        "主要构成",
                        qualifiers=q,
                        predicate="以…为主",
                    )
                )
                continue
            m = DEVELOP.fullmatch(text, lo, hi)
            if m:
                modifier = m["mod"] or ""
                q = [fragment(text, m.span("count"))] if m["count"] else []
                additions.append(
                    _proposal(
                        text,
                        m.span("s"),
                        m.span("p"),
                        m.span("o"),
                        modifier,
                        "研发活动",
                        qualifiers=q,
                    )
                )
                use = PURPOSE.match(text, hi)
                if (
                    use
                    and modifier not in ("不", "未")
                    and not INVALID.search(use["o"])
                    and not any(r["predicate_start"] == use.start("p") for r in guided)
                ):
                    additions.append(
                        _proposal(
                            text,
                            m.span("o"),
                            use.span("p"),
                            use.span("o"),
                            modifier,
                            "研发对象继承",
                            inherited=True,
                        )
                    )
                continue
            m = PERIOD.match(text, lo, hi)
            if m:
                value = AMOUNT.fullmatch(text, m.end(), hi)
                if (
                    not value
                    or value["unit"] not in ("天", "周", "个月", "年", "小时")
                    or INVALID.search(m["s"])
                ):
                    if not text[m.end() : hi].strip(".… "):
                        trace.record(
                            "missing_object",
                            "周期缺少取值",
                            m.span("p"),
                            m.span("s"),
                            source="周期属性",
                        )
                    continue
                q = [fragment(text, m.span("freq"))] if m["freq"] else []
                if REFERENCE.fullmatch(m["s"]):
                    trace.record(
                        "reference",
                        "所指产品与给药周期待核",
                        m.span("p"),
                        m.span("s"),
                        value.span(),
                        source="周期属性",
                        status="pending",
                        polarity="肯定",
                        modality="陈述",
                        qualifiers=q,
                        measurements=[amount(value)],
                    )
                    continue
                additions.append(
                    _proposal(
                        text,
                        m.span("s"),
                        m.span("p"),
                        value.span(),
                        "",
                        "周期属性",
                        qualifiers=q,
                        measurements=[amount(value)],
                        local_subject=True,
                    )
                )
                continue
            m = RESULT.fullmatch(text, lo, hi)
            if m and not INVALID.search(m["s"]):
                q = [fragment(text, m.span("scope"))] if m["scope"] else []
                additions.append(
                    _proposal(
                        text,
                        m.span("s"),
                        m.span("p"),
                        m.span("o"),
                        "",
                        "试验结果",
                        qualifiers=q,
                        local_subject=True,
                    )
                )
                continue
            for pattern, source in (
                (DESIGN, "剂型设计"),
                (ASSESS, "评价活动"),
                (LEGAL, "适用范围"),
            ):
                m = pattern.fullmatch(text, lo, hi)
                if not m or INVALID.search(m["o"]):
                    continue
                prop = _proposal(
                    text, m.span("s"), m.span("p"), m.span("o"), m["mod"] or "", source
                )
                if pattern is LEGAL and re.search(r"本品|该产品|该制剂", m["s"]):
                    if not any(
                        c["evidence"] == trace.evidence
                        and c["stage"] == "reference"
                        and c["predicate_start"] == m.start("p")
                        for c in trace.rows
                    ):
                        trace.record(
                            "reference",
                            "所指产品待核",
                            m.span("p"),
                            m.span("s"),
                            m.span("o"),
                            source=source,
                            status="pending",
                            polarity=prop[2]["polarity"],
                            modality=prop[2]["modality"],
                        )
                    continue
                additions.append(prop)
    # Avoid a second, shorter parse of the same predicate in the same clause.
    return [
        p
        for p in proposals
        if not any(
            p[2]["predicate_start"] < a[2]["predicate_end"]
            and a[2]["predicate_start"] < p[2]["predicate_end"]
            for a in additions
        )
    ] + additions


def check_scope(text, relations, trace, local):
    """Catch a negated antecedent or a missing-evidence prefix before admission."""
    spans = {m["id"]: (m["start"], m["end"]) for m in local}
    properties = list(PROPERTY.finditer(text))
    for r in relations:
        a, b = r["predicate_start"], r["predicate_end"]
        start = max(text.rfind(c, 0, a) for c in "。；;！？!?\n") + 1
        prefix = text[start:a]
        subject, obj = (spans[r[k + "_mention"]] for k in ("subject", "object"))
        prop = next(
            (m for m in properties if m.start("p") < b and a < m.end("p")), None
        )
        if prop and (prop.span("p") != (a, b) or prop.span("s") != subject):
            trace.record(
                "overlap",
                "谓词截断了完整属性表达",
                (a, b),
                subject,
                obj,
                source="属性边界",
            )
            continue
        if text[a:b] in ("包括", "包含") and subject[1] <= a:
            scope = next(
                (
                    m
                    for m in SCOPE_PREFIX.finditer(text, start, subject[0])
                    if m.end() == subject[0]
                ),
                None,
            )
            if scope and not any(
                q["start"] == scope.start() for q in r.get("qualifiers", [])
            ):
                r.setdefault("qualifiers", []).append(fragment(text, scope.span()))
        if re.search("成分|组分|剂型", text[a:b]) and AMBIGUOUS_VALUE.search(
            text[slice(*obj)]
        ):
            trace.record(
                "attribute",
                "存在备选值或不确定表达",
                (a, b),
                subject,
                obj,
                status="pending",
                source="取值校验",
            )
            continue
        if UNSUPPORTED.search(prefix) or (
            r["predicate"] in ("用于治疗", "用于预防")
            and re.search(
                r"(?:不|未|没有|并非)(?:计划|拟)?(?:开发|研发|研制)[^，,]{1,32}[，,]\s*$",
                prefix,
            )
        ):
            trace.record(
                "scope",
                "缺少支持证据或前件被否定",
                (a, b),
                subject,
                obj,
                source="范围校验",
            )
            continue
        yield r


def _named(text):
    match = DECLARATION.fullmatch(text)
    if (
        not match
        or INVALID.search(match["name"])
        or re.search(
            r"本品|产品名称|另|及|与|或|和|以上|如下|等|待补|不详|^X+$|^\d+$",
            match["name"],
        )
    ):
        return None
    return match


def _declaration(units, index, row):
    """Only one explicit antecedent. No heading, blank line or intervening table."""
    unit = units[index]
    text = unit.text
    start = row["subject"]["start"]
    prefix = text[:start]
    declaration = _named(prefix)
    if declaration and prefix.endswith(("。", ".")):
        origin = unit
    elif not prefix.strip() and index:
        origin = units[index - 1]
        if not origin.code.startswith("P") or not (
            unit.code[1:].isdigit()
            and origin.code[1:].isdigit()
            and int(unit.code[1:]) == int(origin.code[1:]) + 1
        ):
            return None
        declaration = _named(origin.text)
        if index >= 2 and _named(units[index - 2].text):
            return None
    else:
        return None
    if declaration:
        return origin, declaration.span("name")


def _references(document, units, nodes, mentions, relations, rows, evidence):
    """Promote a complete, unconditional, anchored attribute, keeping original pronoun offsets."""
    positions = {u.code: i for i, u in enumerate(units)}
    by_unit = defaultdict(list)
    for m in mentions:
        by_unit[m["unit"]].append(m)
    remaining = []
    for row in rows:
        if (
            row["stage"] != "reference"
            or row["status"] != "pending"
            or row["missing"]
            or not REFERENCE.fullmatch(row["subject"]["text"])
            or row["sources"] != ["属性"]
            or row["modality"] != "陈述"
        ):
            remaining.append(row)
            continue
        eid = row["evidence"]
        code = evidence[eid]["unit"]
        text = evidence[eid]["text"]
        anchor = _declaration(units, positions[code], row)
        if (
            not anchor
            or is_question(text)
            or CONDITIONAL.search(text[: row["predicate_start"]])
            or INVALID.search(row["object"]["text"])
            or AMBIGUOUS_VALUE.search(row["object"]["text"])
            or row["object"]["text"] == anchor[0].text[slice(*anchor[1])]
        ):
            remaining.append(row)
            continue
        origin, span = anchor
        key = document + "/" + origin.code
        evidence.setdefault(
            key,
            {
                "document": document,
                "unit": origin.code,
                "location": origin.location,
                "text": origin.text,
            },
        )
        ref = dict(
            fragment(origin.text, span), evidence=key, reason="相邻的明确名称声明"
        )
        s, o = [
            (row[side]["start"], row[side]["end"]) for side in ("subject", "object")
        ]
        p = row["predicate_start"], row["predicate_end"]
        proposal = _proposal(
            text,
            s,
            p,
            o,
            "",
            "明确指代",
            reference=ref,
            context=[key] if key != eid else [],
        )
        local = by_unit[code]
        known = {m["id"] for m in local}
        before = len(relations)
        append_proposals(
            text, local, nodes, relations, eid, document, code, [], [proposal], None
        )
        if len(relations) == before:
            remaining.append(row)
            continue
        mentions.extend(m for m in local if m["id"] not in known)
        r = relations[-1]
        r["sources"] = ["属性", "明确指代"]
        subject = next(m for m in local if m["id"] == r["subject_mention"])
        antecedent = next(
            (m for m in by_unit[origin.code] if (m["start"], m["end"]) == span), None
        )
        if not antecedent:
            mid = f"{key}/{span[0]}-{span[1]}"
            antecedent = dict(
                id=mid,
                document=document,
                unit=origin.code,
                node=mid,
                concept=None,
                choices=[],
                **fragment(origin.text, span),
            )
            mentions.append(antecedent)
            by_unit[origin.code].append(antecedent)
        identity = antecedent["id"] + "/entity"
        nodes.setdefault(
            identity,
            {
                "id": identity,
                "name": ref["text"],
                "type": "文档产品",
                "type_id": None,
                "concept": None,
                "class_concept": antecedent["concept"],
            },
        )
        antecedent["node"] = identity
        subject.update(node=identity, reference=ref, context=r["context"])
        r["subject"] = identity
    rows[:] = remaining


def bind_document(document, units, nodes, mentions, relations, rows, evidence):
    """Keep occurrence IDs and lexical concepts while assigning local graph IDs."""
    _references(document, units, nodes, mentions, relations, rows, evidence)
    by_id = {m["id"]: m for m in mentions}
    developments = {}
    for r in relations:
        s, o = (by_id[r[k + "_mention"]] for k in ("subject", "object"))
        text = evidence[r["evidence"]]["text"]
        if SPEAKER.fullmatch(s["text"]) and not QUOTED.search(text):
            key = document + "/speaker"
            nodes.setdefault(
                key,
                {
                    "id": key,
                    "name": s["text"],
                    "type": "文档陈述方",
                    "type_id": None,
                    "concept": None,
                },
            )
            s.update(node=key, link_reason="同一文档中未引述他人的自称")
        if r.pop("local_subject", False):
            key = s["id"] + "/event"
            nodes[key] = {
                "id": key,
                "name": s["text"],
                "display_name": f"{s['text']} · {s['unit']}",
                "type": "文档观察对象",
                "type_id": None,
                "concept": None,
                "class_concept": s["concept"],
            }
            s["node"] = key
        if (
            r["predicate"] in {"开发", "研发", "研制"}
            and r["polarity"] == "肯定"
            and re.fullmatch(
                r"[\u3400-\u9fffA-Za-z0-9-]{1,20}(?:制剂|滴剂|产品|药物|片剂|胶囊|喷剂)",
                o["text"],
            )
        ):
            developments[r["evidence"], o["end"]] = (r, o)
    for r in relations:
        s = by_id[r["subject_mention"]]
        pair = developments.get((r["evidence"], s["end"]))
        if not pair or r["predicate"] not in ("用于治疗", "用于预防"):
            continue
        previous, obj = pair
        gap = evidence[r["evidence"]]["text"][s["end"] : r["predicate_start"]]
        if not re.fullmatch(r"\s*[，,]\s*", gap) or not (
            obj["start"] <= s["start"] and obj["text"].endswith(s["text"])
        ):
            continue
        key = obj["id"] + "/entity"
        nodes[key] = {
            "id": key,
            "name": obj["text"],
            "type": "文档产品",
            "type_id": None,
            "concept": None,
            "class_concept": s["concept"],
        }
        ref = dict(
            fragment(evidence[r["evidence"]]["text"], (obj["start"], obj["end"])),
            evidence=r["evidence"],
            reason="研发对象与紧邻用途分句共指",
        )
        s.update(node=key, reference=ref)
        obj["node"] = key
        r["reference"] = ref
        if previous["modality"] in {"计划", "推测"}:
            r["modality"] = previous["modality"]
    for r in relations:
        for side in ("subject", "object"):
            r[side] = by_id[r[side + "_mention"]]["node"]
    used = {m["node"] for m in mentions} | {
        m["concept"] for m in mentions if m["concept"]
    }
    for key in list(nodes):
        if key not in used:
            del nodes[key]
