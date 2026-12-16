"""Domain taxonomy, provenance and candidate-level resolution (no model calls)."""

import json
import unicodedata

from fastapi import HTTPException

from .store import now, pack, uid, review_catalog_state, effective_concepts

PROVISIONAL = {"pending", "hold"}
USABLE = PROVISIONAL | {"active"}
DEFAULT = "领域术语"


def normalize(word):
    return " ".join(unicodedata.normalize("NFKC", word).casefold().split())


def domain_of(con, lib):
    row = con.execute("SELECT domain FROM libraries WHERE id=?", (lib,)).fetchone()
    if not row:
        raise KeyError("词库不存在")
    return row[0]


def all_types(con, domain):
    if not con.execute("SELECT 1 FROM domains WHERE id=?", (domain,)).fetchone():
        raise KeyError("领域不存在")
    return {
        r[0]: json.loads(r[1])
        for r in con.execute(
            """SELECT id,payload FROM semantic_types
               WHERE domain=? AND json_extract(payload,'$.status') <> 'deleted'
               ORDER BY rowid""",
            (domain,),
        )
    }


def labels(record):
    return [record["name"], record["en"], *record["aliases"]]


def resolve(types, key):
    seen = set()
    while key in types and key not in seen:
        seen.add(key)
        record = types[key]
        if record["status"] != "merged":
            return record
        key = record["target"]
    return None


def match(types, label):
    if not label:
        return None
    k = normalize(label)
    for r in types.values():
        if any(normalize(v) == k for v in labels(r) if v):
            return resolve(types, r["id"])
    return None


def summary(record, types):
    if not record:
        return None
    info = {
        k: record[k]
        for k in (
            "id",
            "name",
            "status",
            "definition",
            "aliases",
            "en",
            "positive",
            "negative",
            "revision",
            "origin",
        )
    }
    ancestors = []
    parent = resolve(types, record["parent"])
    while parent and parent["id"] not in {a["id"] for a in ancestors}:
        ancestors.append(dict(id=parent["id"], name=parent["name"]))
        parent = resolve(types, parent["parent"])
    info["ancestors"] = ancestors
    return info


def save(con, record, action, actor, note=""):
    record["revision"] += 1
    record["updated"] = now()
    con.execute(
        """INSERT INTO semantic_types VALUES(?,?,?)
                ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
        (record["id"], record["domain"], pack(record)),
    )
    con.execute(
        """INSERT INTO type_events(type_id,action,actor,note,created,snapshot)
        VALUES (?,?,?,?,?,?)""",
        (record["id"], action, actor, note, record["updated"], pack(record)),
    )


def blank(domain, name, origin):
    return dict(
        id=uid("ST"),
        domain=domain,
        name=name,
        definition="",
        aliases=[],
        en="",
        positive=[],
        negative=[],
        parent="",
        target="",
        origin=origin,
        status="pending",
        revision=0,
        evidence=[],
    )


def suggest(con, domain, types, label, origin, *, fields=None, evidence=None):
    if (
        not isinstance(label, str)
        or not 0 < len(label.strip()) <= 100
        or label.strip() == DEFAULT
    ):
        return None
    label = label.strip()
    r = match(types, label)
    if r and r["status"] not in PROVISIONAL:
        return r
    created = not r
    if created:
        r = blank(domain, label, origin)
        types[r["id"]] = r
    before = pack(r)
    if fields:
        for key in ("definition", "en", "positive", "negative", "aliases", "parent"):
            if not r[key] and fields.get(key):
                r[key] = fields[key]
    if evidence and evidence not in r["evidence"]:
        r["evidence"].append(evidence)
    if created or before != pack(r):
        save(con, r, "suggest" if created else "enrich", origin)
    return r


def import_labels(con):
    for (domain,) in con.execute("SELECT id FROM domains"):
        types = all_types(con, domain)
        for (lib,) in con.execute("SELECT id FROM libraries WHERE domain=?", (domain,)):
            for record in effective_concepts(
                con, lib, *review_catalog_state(con, lib)
            ).values():
                suggest(con, domain, types, record["type"], "历史概念")
            for label, mode in con.execute(
                """SELECT DISTINCT json_extract(advice,'$.type'),t.mode
                    FROM task_candidates tc JOIN tasks t ON tc.task=t.id WHERE t.library=?""",
                (lib,),
            ):
                suggest(
                    con,
                    domain,
                    types,
                    label,
                    "历史导入" if mode == "imported" else "AI 发现",
                )


def candidate_types(con, candidate, types, task=""):
    sources = []
    selected = None
    assigned = con.execute(
        "SELECT type_id FROM type_assignments WHERE candidate=?", (candidate,)
    ).fetchone()
    manual = resolve(types, assigned[0]) if assigned else None
    for t, method, advice in con.execute(
        """SELECT tc.task,tc.method,tc.advice FROM task_candidates tc
          JOIN tasks t ON tc.task=t.id WHERE candidate=? ORDER BY t.seq DESC""",
        (candidate,),
    ):
        data = json.loads(advice)
        label = data.get("type", "")
        r = resolve(types, data.get("type_id")) or match(types, label)
        sources.append(
            dict(
                task=t,
                method=method,
                label=label,
                id=r["id"] if r else None,
                status=r["status"] if r else "unknown",
            )
        )
        if t == task:
            selected = r
    if task and not any(s["task"] == task for s in sources):
        raise HTTPException(422, "所选任务未命中该候选")
    options = {s["id"]: types[s["id"]] for s in sources if s["status"] in USABLE}
    active = [r for r in options.values() if r["status"] == "active"]
    # General labels and specific descendants may both be valid.
    parents = {a["id"] for r in active for a in summary(r, types)["ancestors"]}
    leaves = [r for r in active if r["id"] not in parents]
    explicit = bool(manual and manual["status"] in USABLE)
    if explicit:
        chosen = manual
    elif len(leaves) == 1:
        chosen = leaves[0]
    elif selected and selected["status"] in USABLE:
        chosen = selected
    elif len(options) == 1:
        chosen = next(iter(options.values()))
    else:
        chosen = None
    return dict(
        task=task,
        manual=explicit,
        selected=summary(chosen, types),
        alternatives=[summary(r, types) for r in options.values() if r != chosen],
        sources=sources,
        conflict=not explicit and len(leaves) > 1,
        ambiguous=not chosen and len(options) > 1,
    )


def concept_type(types, r):
    return resolve(types, r.get("type_id")) or match(types, r["type"])


def bind_type(con, lib, record, previous=None):
    domain = domain_of(con, lib)
    types = all_types(con, domain)
    current = match(types, record["type"])
    if current and current["status"] not in USABLE:
        if previous and previous["type"] == record["type"]:
            return
        raise HTTPException(422, "该类型已驳回或停用，请选择其他语义类型")
    if not current:
        current = suggest(con, domain, types, record["type"], "人工建议")
    if current:
        record.update(type=current["name"], type_id=current["id"])
    else:
        record.pop("type_id", None)


def active_catalog(types):
    return [summary(r, types) for r in types.values() if r["status"] == "active"]


def refresh_drafts(con, domain, types, key):
    """Resolve existing draft references in the same transaction as a rename or merge."""
    changed = types[key]
    target = resolve(types, key)
    names = {normalize(label) for label in labels(changed) if label}
    drafts = con.execute(
        """SELECT d.* FROM drafts d JOIN libraries l ON d.library=l.id
        WHERE l.domain=?""",
        (domain,),
    ).fetchall()
    for draft in drafts:
        record = json.loads(draft["payload"])
        if record.get("type_id") != key and normalize(record["type"]) not in names:
            continue
        record.update(type=target["name"], type_id=target["id"])
        con.execute(
            "UPDATE drafts SET payload=? WHERE library=? AND concept=?",
            (pack(record), draft["library"], draft["concept"]),
        )


def revision(con, domain):
    return con.execute(
        """SELECT coalesce(max(e.seq),0) FROM type_events e JOIN semantic_types s
         ON e.type_id=s.id WHERE s.domain=?""",
        (domain,),
    ).fetchone()[0]


def annotate(records, types):
    for record in records:
        r = concept_type(types, record)
        if r and r["status"] in USABLE:
            record.update(
                type_id=r["id"], type=r["name"], semantic_type=summary(r, types)
            )
        elif r:
            record["type"] = DEFAULT
            record.pop("type_id", None)


def task_types(con, lib):
    types = all_types(con, domain_of(con, lib))
    return {
        k: {name: value for name, value in r.items() if name != "evidence"}
        for k, r in types.items()
        if r["status"] in {"active", "merged"}
    }
