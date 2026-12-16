"""Keep measured values as source spans. No conversions or inferred units."""

import re

COMPARATORS = {
    "超过": ">",
    "大于": ">",
    "高于": ">",
    "低于": "<",
    "小于": "<",
    "不少于": ">=",
    "至少": ">=",
    "不低于": ">=",
    "不超过": "<=",
    "不高于": "<=",
    "≤": "<=",
    "≥": ">=",
    "为": "=",
    "约": "≈",
}
AMOUNT = re.compile(
    r"(?P<operator>不超过|不低于|不高于|不少于|至少|超过|高于|低于|大于|小于|为|约|[<>]=?|[≥≤=≈])?"
    r"\s*(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>(?:[kcmμµun]?g|[mμµu]?l|mmol|iu|%|％|小时|天|周|个月|年|次|片|支)"
    r"(?:\s*/\s*(?:[kcmμµun]?g|[mμµu]?l|day|h|小时|天|日|周|月|次|片|支|管))*)(?![a-z/])",
    re.IGNORECASE,
)
MEASURED_CELL = re.compile(
    r"\s*(?P<amount>" + AMOUNT.pattern + r")(?:[（(](?P<scope>[^()（）\n]+)[）)])?\s*",
    re.IGNORECASE,
)


def amount(m):
    op = m["operator"] or "="
    return dict(
        start=m.start(),
        end=m.end(),
        text=m[0],
        operator=COMPARATORS.get(op, op),
        value=m["value"],
        unit=m["unit"],
    )


def measurements(text):
    """A whole measured cell can contain several route-qualified values."""
    result = []
    for line in re.finditer(r"[^\n]+", text):
        m = MEASURED_CELL.fullmatch(text, line.start(), line.end())
        if not m:
            return []
        item = amount(m)
        if m["scope"]:
            item["scope"] = m["scope"]
        result.append(item)
    return result
