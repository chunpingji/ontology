"""Immutable dictionary editions underneath project terms and versioned concepts."""

import json
from functools import lru_cache

from .documents import ROOT, digest
from .store import now, pack

FILES = {
    "thu-med": ("THUOCL 医学", "THUOCL_medical.txt", "清华大学开放中文词库 · 医学"),
    "pharma": ("制药基础词表", "pharma-core.tsv", "平台编制 · 人药和兽药共用"),
    "human": ("人药专业词表", "pharma-human.tsv", "平台编制 · 人用药品与临床研究"),
    "veterinary": ("兽药专业词表", "pharma-vet.tsv", "平台编制 · 兽药研发与注册"),
    "pk": ("项目药学词表", "pk-aliases-zh.txt", "项目维护 · 中文药学术语及词性"),
    "mesh-pk": ("MeSH 药代写法", "mesh-pk-en.txt", "NLM MeSH 2026 · 药代相关条目"),
}
PIPELINE_VERSION = "2"


@lru_cache(maxsize=1)
def packages():
    # Rows: surface, category, optional POS, standard code, preferred label.
    result = {}
    for key, (name, file, description) in FILES.items():
        rows = []
        code = preferred = ""
        for line in (
            (ROOT / "lexicons" / file).read_text(encoding="utf-8-sig").splitlines()
        ):
            if not line or line.startswith("#"):
                if key == "mesh-pk" and line.startswith("# D"):
                    code, preferred = line[2:].strip(), ""
                continue
            term, _, extra = line.partition("\t")
            if code and not preferred:
                preferred = term
            category = (
                extra
                if file.endswith(".tsv")
                else ("医学" if key == "thu-med" else "药代动力学")
            )
            rows.append(
                [term, category, "NOUN" if extra == "NOUN" else "", code, preferred]
            )
        payload = pack(rows)
        result[key] = (
            name,
            description,
            file,
            len(rows),
            payload,
            digest(payload.encode()),
        )
    return result


def save_edition(con, key, count, payload, sha, origin):
    existing = con.execute(
        "SELECT id FROM lexicon_editions WHERE lexicon=? AND digest=?", (key, sha)
    ).fetchone()
    if existing:
        return existing[0]
    number = con.execute(
        "SELECT coalesce(max(number),0)+1 FROM lexicon_editions WHERE lexicon=?", (key,)
    ).fetchone()[0]
    edition = key + "-" + sha[:24]
    con.execute(
        "INSERT INTO lexicon_editions VALUES(?,?,?,?,?,?,?,?)",
        (edition, key, number, sha, now(), count, payload, pack(origin)),
    )
    return edition


def install(con):
    for key, (name, description, file, count, payload, sha) in packages().items():
        layer = "project" if key == "pk" else "platform"
        con.execute(
            "INSERT OR IGNORE INTO lexicons VALUES(?,?,?,NULL,NULL,?)",
            (key, name, layer, description),
        )
        save_edition(
            con, key, count, payload, sha, {"file": file, "source": description}
        )


def defaults(domain, name, key):
    vet = domain == "vet" or "兽药" in name
    human = any(t in name for t in ("人药", "人用药", "临床药"))
    pharma = vet or human or domain == "qc" or "制药" in name or "药学" in name
    if key == "human":
        return human
    if key == "veterinary":
        return vet
    return pharma and key in FILES


def catalog(con, domain, library=None):
    row = con.execute("SELECT name FROM domains WHERE id=?", (domain,)).fetchone()
    if not row:
        raise KeyError("领域不存在")
    result = []
    for r in con.execute(
        """SELECT l.*,e.id AS edition,e.number,e.entry_count,e.digest,e.origin,
           s.enabled,s.suppress,coalesce(s.revision,0) AS revision
        FROM lexicons l LEFT JOIN lexicon_settings s ON s.domain=? AND s.lexicon=l.id
        JOIN lexicon_editions e ON e.id=coalesce(s.edition,(
            SELECT id FROM lexicon_editions WHERE lexicon=l.id ORDER BY number DESC LIMIT 1))
        WHERE (l.domain IS NULL OR l.domain=?) AND (l.library IS NULL OR l.library=?)
        ORDER BY CASE l.layer WHEN 'platform' THEN 0 WHEN 'standard' THEN 1 ELSE 2 END,l.rowid""",
        (domain, domain, library),
    ):
        enabled = (
            defaults(domain, row[0], r["id"])
            if r["enabled"] is None
            else bool(r["enabled"])
        )
        result.append(
            dict(
                dict(r),
                enabled=enabled,
                suppress=bool(r["suppress"]),
                origin=json.loads(r["origin"]),
            )
        )
    return result


def pin(con, domain, library):
    return [
        {
            k: r[k]
            for k in (
                "id",
                "name",
                "layer",
                "edition",
                "number",
                "entry_count",
                "suppress",
            )
        }
        for r in catalog(con, domain, library)
        if r["enabled"]
    ]


def read_edition(con, edition):
    r = con.execute(
        "SELECT payload FROM lexicon_editions WHERE id=?", (edition,)
    ).fetchone()
    if not r:
        raise KeyError("任务引用的词表版本不存在")
    return json.loads(r[0])


def resolve(con, pinned, records, codes=None):
    # A task uses only its pinned editions, even if a reviewer has since disabled one.
    forms = {}
    suppressed = set()
    for item in pinned:
        for term, _, pos, code, preferred in read_edition(con, item["edition"]):
            if codes is not None and code:
                codes.setdefault(term.casefold(), []).append(
                    (item["name"], code, preferred, item["edition"])
                )
            forms[term] = pos or forms.get(term, "")
            if item["suppress"]:
                suppressed.add(term)
    for r in records:
        for term in [r["name"], r.get("en"), *(f["text"] for f in r["forms"])]:
            if term:
                forms.setdefault(term, "")
    return tuple(forms.items()), frozenset(suppressed)
