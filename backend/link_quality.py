"""Non-destructive alias checks for v3. Keep the input snapshot and all evidence."""

import re
from collections import defaultdict

from .relations import resolve

ROUTE = re.compile(r"(?:给药|给药方式|给药途径)$")
FORM = re.compile(
    r"(?:滴剂|喷剂|浇泼剂|注射剂|片剂|胶囊剂|混悬剂|颗粒剂|散剂|溶液剂|乳剂)$"
)
SPECIFIC_HOST = re.compile(
    r"^(?:犬猫|犬|猫|牛|羊|猪|马|禽)(?:体内外|体内|体外)?(?:寄生虫|寄生虫病|寄生虫感染)$"
)


def conflict(word, record):
    """Only reject demonstrably different roles, never resolve by ID or length."""
    name = record["name"]
    if name == word:
        return None
    if ROUTE.search(name) and FORM.fullmatch(word):
        return "剂型与给药途径不可互作同义词"
    if SPECIFIC_HOST.fullmatch(name) and word in {"寄生虫", "寄生虫病", "寄生虫感染"}:
        return "通用写法缺少限定宿主"
    return None


def choose(word, ids, definitions, records):
    rejected = {
        key: reason for key in sorted(ids) if (reason := conflict(word, records[key]))
    }
    valid = ids - rejected.keys()
    selected = resolve(word, valid, definitions, records)
    audit = {}
    if rejected:
        audit["rejected_choices"] = sorted(rejected)
        audit["link_reason"] = "、".join(sorted(set(rejected.values())))
    if not selected and len(valid) > 1:
        # A bare untyped placeholder and a single typed entry with the same
        # canonical name can share a link. Two classified senses stay distinct.
        typed = [
            k for k in valid if records[k].get("type") not in ("", None, "领域术语")
        ]
        if len(typed) == 1 and all(
            records[k]["name"] == word
            and (
                k == typed[0]
                or (
                    records[k].get("definition", "").strip() in ("", word)
                    and not records[k].get("forms")
                    and not records[k].get("en")
                )
            )
            for k in valid
        ):
            selected = typed[0]
            audit["link_reason"] = (
                "规范名相同，仅一个候选有明确分类，保留其他候选供复核"
            )
        else:
            audit["link_reason"] = "名称或写法对应多个义项，需结合原文消歧"
    return selected, sorted(valid), audit


def issues(records, mentions):
    """Rank collisions by actual mention count, including duplicate canonical names."""
    names = defaultdict(list)
    counts = defaultdict(int)
    for m in mentions:
        counts[m["text"]] += 1
    for r in records:
        for word in {r["name"], r.get("en"), *(f["text"] for f in r["forms"])} - {
            "",
            None,
        }:
            names[word].append(r)
    findings = []
    for word, options in names.items():
        bad = [
            {"id": r["id"], "reason": reason}
            for r in options
            if (reason := conflict(word, r))
        ]
        if len(options) < 2 and not bad:
            continue
        findings.append(
            {
                "word": word,
                "mentions": counts[word],
                "kind": "写法冲突"
                if bad
                else "同名概念"
                if sum(r["name"] == word for r in options) > 1
                else "多义写法",
                "conflicts": bad,
                "concepts": [
                    {k: r[k] for k in ("id", "name", "type")} for r in options
                ],
            }
        )
    return sorted(findings, key=lambda x: (-x["mentions"], x["word"]))
