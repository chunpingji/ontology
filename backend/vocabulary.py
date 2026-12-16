"""Immutable dictionary editions underneath project terms and versioned concepts."""

import json

from .documents import digest
from .store import now, pack

PIPELINE_VERSION = "2"


def save_edition(con, key, count, payload, sha, origin, *, upload=None, parser=None):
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
    if upload is not None:
        archive_source(
            con, edition, origin["file"], upload, parser or {"format": "table"}
        )
    return edition


def archive_source(con, edition, name, data, parser, asset=None):
    con.execute(
        """INSERT INTO lexicon_sources(edition,name,digest,content,parser,asset)
        VALUES(?,?,?,?,?,?) ON CONFLICT(edition) DO NOTHING""",
        (edition, name, digest(data), data, pack(parser), asset),
    )


def catalog(con, domain, library=None):
    row = con.execute("SELECT name FROM domains WHERE id=?", (domain,)).fetchone()
    if not row:
        raise KeyError("领域不存在")
    result = []
    for r in con.execute(
        """SELECT l.*,e.id AS edition,e.number,e.entry_count,e.digest,e.origin,
           s.enabled,s.suppress,coalesce(s.revision,0) AS revision,d.domains,d.keywords,d.parser
        FROM lexicons l LEFT JOIN lexicon_settings s ON s.domain=? AND s.lexicon=l.id
        LEFT JOIN lexicon_defaults d ON d.lexicon=l.id
        JOIN lexicon_editions e ON e.lexicon=l.id AND e.id=coalesce(s.edition,d.edition,(
            SELECT id FROM lexicon_editions WHERE lexicon=l.id ORDER BY number DESC LIMIT 1))
        WHERE (l.domain IS NULL OR l.domain=?) AND (l.library IS NULL OR l.library=?)
        ORDER BY CASE l.layer WHEN 'platform' THEN 0 WHEN 'standard' THEN 1 ELSE 2 END,l.rowid""",
        (domain, domain, library),
    ):
        item = dict(r)
        domains, keywords = item.pop("domains"), item.pop("keywords")
        if item["enabled"] is None and domains is not None:
            item["enabled"] = domain in json.loads(domains) or any(
                word in row["name"] for word in json.loads(keywords)
            )
        item.update(
            parser=json.loads(item["parser"]) if item["parser"] else None,
            enabled=bool(item["enabled"]),
            suppress=bool(item["suppress"]),
            origin=json.loads(item["origin"]),
        )
        result.append(item)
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
