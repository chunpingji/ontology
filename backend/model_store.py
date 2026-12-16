"""Append-only, domain-scoped snapshots for modeling suggestions and preview sets."""

import json

from . import ontology, semantic
from .store import now, pack
from .type_api import check


def unpack(row):
    item = dict(row)
    item.update(json.loads(item.pop("payload")))
    return item


def history(con, domain, category, key):
    return [
        unpack(r)
        for r in con.execute(
            "SELECT * FROM modeling_events WHERE domain=? AND category=? AND id=? ORDER BY revision DESC",
            (domain, category, key),
        )
    ]


def current(con, domain, category, key, revision=None):
    row = con.execute(
        "SELECT * FROM modeling_events WHERE domain=? AND category=? AND id=? ORDER BY revision DESC LIMIT 1",
        (domain, category, key),
    ).fetchone()
    check(row, "当前领域未找到该记录", 404)
    check(
        revision is None or row["revision"] == revision, "记录已更新，请刷新后核对", 409
    )
    return unpack(row)


def latest(con, domain, category):
    return [
        unpack(r)
        for r in con.execute(
            """SELECT e.* FROM modeling_events e
    WHERE domain=? AND category=? AND revision=(SELECT MAX(revision) FROM modeling_events
    WHERE domain=e.domain AND category=e.category AND id=e.id) ORDER BY e.rowid DESC""",
            (domain, category),
        )
    ]


def append(con, domain, category, key, revision, actor, action, note, **values):
    con.execute(
        "INSERT INTO modeling_events VALUES(?,?,?,?,?,?,?,?,?)",
        (
            domain,
            category,
            key,
            revision + 1,
            action,
            actor,
            now(),
            note.strip(),
            pack(values),
        ),
    )
    return {"id": key, "revision": revision + 1, "status": values["status"]}


def changes(con, domain):
    result = {}
    for r in con.execute(
        """SELECT id,status,proposal,'model' AS source FROM ontology_changes WHERE domain=?
           UNION ALL SELECT id,status,proposal,'feedback' AS source FROM predicate_feedback WHERE domain=?""",
        (domain, domain),
    ):
        p = json.loads(r["proposal"])
        kind = p.get("kind") or ("expression" if p.get("target") else "predicate")
        result[r["id"]] = {
            "id": r["id"],
            "status": r["status"],
            "kind": kind,
            "source": r["source"],
            "name": p.get("name") or p.get("concept_name"),
            "proposal": p,
        }
    return result


def versions(con, domain):
    return {
        "version": ontology.published(con, domain)[0],
        "classes": semantic.revision(con, domain),
        "libraries": dict(
            con.execute("SELECT id,version FROM libraries WHERE domain=?", (domain,))
        ),
    }
