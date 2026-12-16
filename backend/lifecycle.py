"""Candidate ownership, concept drafts and publication share a single write transaction."""

import json
from copy import deepcopy
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import semantic as sem
from .definitions import definition_origin
from .documents import digest
from .store import candidate_source, database, now, pack, review_catalog_state, snapshot

router = APIRouter(prefix="/api/libraries/{lib}")


class Decision(BaseModel):
    name: str = Field(default="", max_length=300)
    definition: str | None = Field(default=None, max_length=3000)
    definition_suggestion: str | None = None
    semantic_type: str = Field(default="领域术语", max_length=100)
    form_type: str = Field(default="同义词", max_length=100)
    concept_id: str = ""


class Review(Decision):
    action: Literal["new", "alias", "hold", "exclude"]
    revision: int | None = Field(default=None, ge=0)
    actor: str = Field(default="本地审校人", max_length=160)
    note: str = Field(default="", max_length=1000)


class Item(Decision):
    id: str
    revision: int = Field(ge=0)
    action: Literal["new", "alias", "hold", "exclude", "restore", "cancel"]


class Operation(BaseModel):
    actor: str = Field(min_length=1, max_length=160)
    note: str = Field(default="", max_length=1000)


class Batch(Operation):
    items: list[Item] = Field(min_items=1)


class Discard(Operation):
    ids: list[str] = Field(min_items=1)


class Confirmation(BaseModel):
    base: str
    token: str = Field(min_length=1)


class SaveBatch(Batch, Confirmation):
    pass


class SaveDiscard(Discard, Confirmation):
    pass


class PublishSelection(BaseModel):
    ids: list[str] = Field(min_items=1)


class Publish(Operation, Confirmation):
    ids: list[str] | None = Field(default=None, min_items=1)


def nonempty(value, label):
    if not value.strip():
        raise HTTPException(422, label + "不能为空")
    return value.strip()


def conflict(message):
    raise HTTPException(409, message)


def revision(con, key):
    return con.execute(
        "SELECT coalesce(max(seq),0) FROM candidate_events WHERE candidate=?", (key,)
    ).fetchone()[0]


def log_event(
    con, key, action, source, actor, note, before, after, version, report=None
):
    con.execute(
        """INSERT INTO candidate_events
        (candidate,action,source,actor,note,before_state,after_state,version,created,report)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            key,
            action,
            source,
            nonempty(actor, "操作人"),
            note.strip(),
            pack(before),
            pack(after),
            version,
            now(),
            pack(report) if report else None,
        ),
    )


def ref(record):
    return (
        {k: record[k] for k in ("id", "name", "type", "definition")} if record else None
    )


def state(status, cid, records, correction=False):
    return dict(
        status=status, concept=cid, target=ref(records.get(cid)), correction=correction
    )


def matches(ev, row):
    return (
        ev.get("candidate", row["id"]) == row["id"]
        and ev.get("document") == row["document"]
        and ev.get("unit") == row["code"]
        and ev.get("start") == row["start"]
        and ev.get("end") == row["end"]
    )


def valid_evidence(ev, row):
    return (
        ev.get("kind") == "text"
        and matches(ev, row)
        and ev.get("text") == row["text"]
        and (not ev.get("digest") or ev["digest"] == row["digest"])
        and (
            not ev.get("corpus_version")
            or ev["corpus_version"] == row["corpus_version"]
        )
        and 0 <= row["start"] < row["end"] <= len(row["text"])
        and row["text"][row["start"] : row["end"]] == row["term"]
    )


def slot(record, term):
    if not record:
        return None
    if term in (record["name"], record.get("en")):
        return record
    return next((f for f in record["forms"] if f["text"] == term), None)


def bound(record, row):
    target = slot(record, row["term"])
    return bool(
        target and any(valid_evidence(ev, row) for ev in target.get("evidence", []))
    )


def describe(row):
    return f"「{row['term']}」{row['code']} [{row['start']}, {row['end']})"


def occurrence(row, before, after, action):
    return dict(
        id=row["id"],
        term=row["term"],
        code=row["code"],
        source=row["source"],
        start=row["start"],
        end=row["end"],
        before=before,
        after=after,
        action=action,
    )


def evidence(row):
    return dict(
        kind="text",
        candidate=row["id"],
        document=row["document"],
        source=row["source"],
        corpus_version=row["corpus_version"],
        source_version=f"v{row['number']}" if row["number"] else "",
        digest=row["digest"],
        unit=row["code"],
        url=f"/api/libraries/{row['library']}/documents/{row['document']}/source",
        location=row["location"],
        start=row["start"],
        end=row["end"],
        text=row["text"],
    )


LINKS = """SELECT c.*,u.text,d.digest,d.corpus_version,d.name AS source,
    x.status AS proposed,x.concept AS destination,x.base AS correction_base,
    coalesce((SELECT max(seq) FROM candidate_events WHERE candidate=c.id),0) AS revision
    FROM candidates c JOIN units u ON u.document=c.document AND u.code=c.code
    JOIN document_sources d ON d.id=c.document
    LEFT JOIN candidate_corrections x ON x.candidate=c.id
    WHERE c.library=? AND (c.status IN ('draft','published') OR x.candidate IS NOT NULL)
    ORDER BY c.id"""


def working_id(row):
    return row["destination"] if row["proposed"] else row["concept"]


def validate_edit(con, lib, record):
    for row in con.execute(LINKS, (lib,)):
        if working_id(row) == record["id"] and not bound(record, row):
            conflict(
                f"编辑会移除 {describe(row)} 的归属或原文证据，请先在候选审校中纠正归属"
            )


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False).encode())


def legacy_alias_created(con, row, cid, part):
    # Older saves have no provenance marker. A negative exact match in the
    # original model input establishes that the chosen concept lacked this form.
    if (
        part.get("text") != row["term"]
        or part.get("type") != "同义词"
        or part.get("language") != row["language"]
        or set(part) != {"text", "type", "language", "evidence"}
        or not any(
            "candidate" not in ev and valid_evidence(ev, row) for ev in part["evidence"]
        )
    ):
        return False
    event = con.execute(
        """SELECT report FROM candidate_events
        WHERE candidate=? AND action='alias' AND source='ai' ORDER BY seq DESC LIMIT 1""",
        (row["id"],),
    ).fetchone()
    if not event:
        return False
    report = json.loads(event["report"])
    return report.get("concept") == cid and any(
        r.get("id") == cid and r.get("decision") == "yes" and r.get("exact") is False
        for r in report.get("comparisons", [])
    )


class Workspace:
    def __init__(self, con, lib):
        self.con, self.lib = con, lib
        self.base, raw = review_catalog_state(con, lib)
        self.published = {r["id"]: r for r in snapshot(con, lib, self.base)}
        self.drafts = {k: json.loads(v) for k, v in raw.items()}
        self.records = deepcopy(self.published | self.drafts)
        self.touched = set()
        self.warnings = []
        self.changes = []

    def signature(self, operation):
        links = [
            (
                r["id"],
                r["status"],
                r["concept"],
                r["proposed"],
                r["destination"],
                r["correction_base"],
                r["revision"],
            )
            for r in self.con.execute(LINKS, (self.lib,))
        ]
        return fingerprint(
            [
                self.lib,
                self.base,
                self.drafts,
                links,
                self.con.execute(
                    "SELECT count(*) FROM review_receipts WHERE library=? AND token LIKE 'discard-%'",
                    (self.lib,),
                ).fetchone()[0],
                operation,
                sem.revision(self.con, sem.domain_of(self.con, self.lib)),
            ]
        )

    def detach(self, row, cid):
        record = self.records.get(cid)
        if not bound(record, row):
            conflict(f"{describe(row)} 找不到对应写法和原文证据，请先核对概念 {cid}")
        self.touched.add(cid)
        moved = []
        for part in [record, *record["forms"]]:
            if legacy_alias_created(self.con, row, cid, part):
                part["derived"] = True
            keep = []
            for ev in part.get("evidence", []):
                if valid_evidence(ev, row) or (
                    ev.get("kind") == "image" and ev.get("candidate") == row["id"]
                ):
                    if ev not in moved:
                        moved.append(ev)
                else:
                    keep.append(ev)
                    if ev.get("kind") == "image" and part is slot(record, row["term"]):
                        self.warnings.append(
                            f"{describe(row)} 的原图来源未单独标记，保留在「{record['name']}」，请核对"
                        )
            if "evidence" in part:
                part["evidence"] = keep
        return moved

    def attach(self, row, cid, form_type, moved, restore=False):
        record = self.records.get(cid)
        if not record:
            raise HTTPException(422, "请选择本词库中的概念")
        self.touched.add(cid)
        term = row["term"]
        target = slot(record, term)
        original = slot(self.published.get(cid), term) if restore else None
        if restore:
            if not bound(self.published.get(cid), row):
                conflict(f"{describe(row)} 在发布版中缺少原文证据")
            moved = [
                ev
                for ev in original["evidence"]
                if valid_evidence(ev, row) or ev.get("candidate") == row["id"]
            ]
        if target is None:
            if original and "text" in original:
                target = dict(original, evidence=[])
            else:
                target = dict(
                    text=term,
                    language=row["language"],
                    type=nonempty(form_type, "写法类型"),
                    evidence=[],
                    derived=True,
                )
            record["forms"].append(target)
        entries = target.setdefault("evidence", [])
        for ev in moved or [evidence(row)]:
            if not restore and valid_evidence(ev, row):
                ev = dict(ev, candidate=row["id"])
            if ev.get("kind") == "text" and any(
                valid_evidence(e, row) for e in entries
            ):
                continue
            if ev not in entries:
                entries.append(ev)
        if not bound(record, row):
            conflict(f"{describe(row)} 与原文或写法不一致，无法收录")

    def create(self, row, item, cid):
        name = nonempty(item.name or row["term"], "规范名")
        if item.definition is None and item.definition_suggestion:
            raise HTTPException(422, "采用模型建议时请提交确认后的定义")
        record = dict(
            id=cid,
            name=name,
            en="",
            type=nonempty(item.semantic_type, "语义类型"),
            definition=nonempty(
                row["term"] if item.definition is None else item.definition, "定义"
            ),
            forms=[],
        )
        if (
            name == record["definition"] == row["term"]
            and not item.definition_suggestion
        ):
            record["derived_from"] = row["id"]
        sem.bind_type(self.con, self.lib, record)
        if item.definition_suggestion:
            record["definition_origin"] = definition_origin(
                self.con,
                item.definition_suggestion,
                self.lib,
                name,
                record["type"],
                row["id"],
            )
        self.records[cid] = record

    def decide(self, row, item, actor, note, report=None):
        con, key = self.con, row["id"]
        rev = revision(con, key)
        if item.revision is not None and item.revision != rev:
            conflict(f"{describe(row)} 已被处理，请刷新后重新核对")
        published = row["status"] == "published"
        previous = con.execute(
            "SELECT * FROM candidate_corrections WHERE candidate=?", (key,)
        ).fetchone()
        if previous and previous["base"] != self.base:
            conflict("更正草稿基准版本已变化")
        old = previous if previous else row
        before = state(
            old["status"],
            old["concept"],
            self.published if published and not previous else self.records,
            bool(previous),
        )
        action = item.action
        if (row["status"] == "excluded") != (action == "restore"):
            conflict("仅已排除候选可以恢复审校")
        if action == "cancel" and not previous:
            conflict("该候选没有待发布的更正")
        if action == "hold" and old["status"] == "hold" and not note.strip():
            raise HTTPException(422, "再次保留待核请补充说明")
        if action == "alias" and item.concept_id.strip() == old["concept"]:
            conflict(f"{describe(row)} 已归入该概念，请选择其他概念")
        if (
            published
            and action == "alias"
            and item.concept_id.strip() == row["concept"]
        ):
            conflict("请使用取消更正恢复已发布归属")
        moved = self.detach(row, old["concept"]) if old["concept"] else []
        cid = None
        if action == "new":
            # Preview and commit assign the same ID to this candidate revision.
            cid = "C-" + fingerprint([self.lib, key, rev])[:16]
            if cid in self.records:
                conflict("概念编号已存在")
            self.create(row, item, cid)
        elif action == "alias":
            cid = nonempty(item.concept_id, "目标概念")
        elif action == "cancel":
            cid = row["concept"]
        if cid:
            self.attach(row, cid, item.form_type, moved, action == "cancel")
        status = {
            "new": "draft",
            "alias": "draft",
            "hold": "hold",
            "exclude": "excluded",
            "restore": "pending",
            "cancel": "published",
        }[action]
        if published:
            if action == "cancel":
                con.execute(
                    "DELETE FROM candidate_corrections WHERE candidate=?", (key,)
                )
            else:
                con.execute(
                    "INSERT OR REPLACE INTO candidate_corrections VALUES(?,?,?,?)",
                    (key, self.base, status, cid),
                )
        else:
            con.execute(
                "UPDATE candidates SET status=?,concept=? WHERE id=?",
                (status, cid, key),
            )
        after = state(
            status,
            cid,
            self.published if action == "cancel" else self.records,
            published and action != "cancel",
        )
        if report is not None:
            report["concept"] = cid
        log_event(
            con,
            key,
            action,
            "ai" if report else "manual",
            actor,
            note,
            before,
            after,
            self.base,
            report,
        )
        self.changes.append(occurrence(row, before, after, action))
        return dict(id=key, status=status, concept=cid)

    def flush(self):
        # Delay cleanup until all moves have been applied, including swaps in a batch.
        diffs = []
        for cid in sorted(self.touched):
            record = self.records[cid]
            base = self.published.get(cid)
            prior = self.drafts.get(cid, base)
            for form in list(record["forms"]):
                if form["evidence"]:
                    continue
                if form.get("derived"):
                    record["forms"].remove(form)
                elif any(
                    f["text"] == form["text"] and f["evidence"]
                    for f in (prior or {}).get("forms", [])
                ):
                    self.warnings.append(
                        f"「{record['name']}」中的「{form['text']}」没有其他证据，保留独立或来源未明的写法，请核对"
                    )
            if not record.get("evidence") and not (base or {}).get("evidence"):
                record.pop("evidence", None)
            if not base and not record.get("evidence") and not record["forms"]:
                if record.get("derived_from"):
                    record = None
                else:
                    self.warnings.append(
                        f"「{record['name']}」已无候选证据，保留人工或历史草稿，请核对"
                    )
            if base and record and equivalent(record, base):
                record = base
            if record == base:
                self.con.execute(
                    "DELETE FROM drafts WHERE library=? AND concept=?", (self.lib, cid)
                )
            else:
                self.con.execute(
                    "INSERT OR REPLACE INTO drafts VALUES(?,?,?)",
                    (self.lib, cid, pack(record)),
                )
            if prior != record:
                diffs.append(dict(id=cid, before=prior, after=record))
        return diffs


def equivalent(left, right):
    # Cancelling a correction can reinsert the same evidence in a different order.
    def ordered(record):
        result = deepcopy(record)
        result["forms"].sort(key=lambda f: f["text"])
        for part in [result, *result["forms"]]:
            if "evidence" in part:
                part["evidence"].sort(key=fingerprint)
        return result

    return ordered(left) == ordered(right)


def apply_review(con, row, body, report=None):
    if report is None and body.revision is not None:
        # A retry of the same revision cannot create a second concept or event.
        operation = ["single", row["id"], dict(body)]
        key = Confirmation(
            base=str(body.revision), token="single-" + fingerprint(operation)
        )
        saved = receipt(con, row["library"], key, operation)
        if saved:
            return saved
    if row["status"] not in ("pending", "hold"):
        conflict("这条候选已经处理")
    work = Workspace(con, row["library"])
    result = work.decide(
        row, body, report["model"] if report else body.actor, body.note, report
    )
    work.flush()
    if report is None and body.revision is not None:
        return remember(con, row["library"], key, operation, result)
    return result


def check_token(body, work, token):
    if body.base != work.base or body.token != token:
        conflict("词库版本、候选或草稿已变化，请刷新并重新预览")


def receipt(con, lib, body, operation):
    row = con.execute(
        "SELECT request_hash,result FROM review_receipts WHERE library=? AND token=?",
        (lib, body.token),
    ).fetchone()
    if row:
        if row[0] != fingerprint([body.base, operation]):
            conflict("提交内容与原确认不一致，请重新预览")
        return json.loads(row[1])


def remember(con, lib, body, operation, result):
    con.execute(
        "INSERT INTO review_receipts VALUES(?,?,?,?)",
        (lib, body.token, fingerprint([body.base, operation]), pack(result)),
    )
    return result


def run_batch(lib, body, preview):
    operation = ["review", body.actor, body.note, [dict(i) for i in body.items]]
    if len({i.id for i in body.items}) != len(body.items):
        raise HTTPException(422, "同一处候选不能重复提交")
    with database(True) as con:
        if not preview:
            saved = receipt(con, lib, body, operation)
            if saved:
                return saved
        work = Workspace(con, lib)
        token = work.signature(operation)
        if not preview:
            check_token(body, work, token)
        for item in body.items:
            row = candidate_source(con, lib, item.id)
            work.decide(row, item, body.actor, body.note)
        diffs = work.flush()
        if preview:
            # Type suggestions and candidate events are simulated in this transaction too.
            con.rollback()
            return dict(
                base=work.base,
                token=token,
                items=work.changes,
                diffs=diffs,
                warnings=work.warnings,
            )
        return remember(
            con,
            lib,
            body,
            operation,
            dict(count=len(work.changes), ids=[i.id for i in body.items]),
        )


@router.post("/candidates/batch/preview")
def preview_batch(lib: str, body: Batch):
    return run_batch(lib, body, True)


@router.post("/candidates/batch")
def commit_batch(lib: str, body: SaveBatch):
    return run_batch(lib, body, False)


def publication_ids(ids):
    if ids is None:
        return None
    if not ids or any(not cid.strip() for cid in ids):
        raise HTTPException(422, "请至少选择一个有效的概念草稿")
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "不能重复选择同一草稿")
    return sorted(ids)


def related_drafts(links, selected):
    # A correction moves evidence between two concepts. Include the entire chain
    # in the dependency check, but only expand the selection on explicit request.
    neighbors = {}
    for row in links:
        old, new = row["concept"], row["destination"]
        if row["proposed"] and old and new:
            neighbors.setdefault(old, set()).add(new)
            neighbors.setdefault(new, set()).add(old)
    connected = set(selected)
    queue = list(selected)
    while queue:
        for other in neighbors.get(queue.pop(), ()):
            if other not in connected:
                connected.add(other)
                queue.append(other)
    return connected - selected


def publication(work, ids=None):
    con, lib = work.con, work.lib
    selected = set(work.drafts) if ids is None else set(ids)
    if not selected <= work.drafts.keys():
        conflict("部分草稿已发布、撤回或不属于当前词库，请刷新后重新选择")
    links = list(con.execute(LINKS, (lib,)))
    missing = related_drafts(links, selected) if ids is not None else set()
    required = [
        dict(id=cid, name=work.drafts[cid]["name"])
        for cid in sorted(missing & work.drafts.keys())
    ]
    types = sem.all_types(con, sem.domain_of(con, lib))
    diffs = []
    blockers = []
    if required:
        names = "、".join(f"「{r['name']}」{r['id']}" for r in required)
        blockers.append(f"候选归属更正还涉及 {names}，请一并发布或先取消更正")
    if missing - work.drafts.keys():
        blockers.append("候选归属更正缺少关联草稿，请先核对候选归属")
    # Build the release from the last snapshot. Unselected edits must never
    # enter a published record, including evidence, type labels and aliases.
    records = work.published.copy()
    for cid in work.drafts:
        if cid not in selected:
            continue
        record = work.records[cid]
        records[cid] = record
        if record["id"] != cid:
            blockers.append(f"草稿编号不匹配 {cid}")
        t = sem.concept_type(types, record)
        if t and t["status"] in sem.USABLE:
            record.update(type=t["name"], type_id=t["id"])
        if record["definition"] == record["name"]:
            work.warnings.append(f"「{record['name']}」的定义与规范名相同，请复核")
        diffs.append(dict(id=cid, before=work.published.get(cid), after=record))
    if not missing:
        if ids is not None:
            # Unselected corrections still belong to their original concept in
            # this version. Unselected new candidates are not in the release.
            links = [
                row
                if row["concept"] in selected or working_id(row) in selected
                else dict(row, proposed=None, destination=None)
                for row in links
                if row["status"] == "published"
                or row["concept"] in selected
                or working_id(row) in selected
            ]
        check_publication_links(work, records, selected, links, blockers)
    prefix, num = work.base.rsplit(".", 1)
    version = f"{prefix}.{int(num) + 1}"
    return dict(
        token=work.signature("publish" if ids is None else ["publish", ids]),
        base=work.base,
        version=version,
        diffs=diffs,
        items=work.changes,
        remaining=len(work.drafts) - len(selected),
        required=required,
        warnings=work.warnings,
        blockers=blockers,
    )


def check_publication_links(work, records, selected, links, blockers):
    indexed = {row["id"]: row for row in links}
    # Also check the reverse direction, so a stale duplicate on another concept
    # cannot leak into a snapshot even if the intended association is valid.
    for cid, record in records.items():
        for part in [record, *record["forms"]]:
            for ev in part.get("evidence", []):
                if not ev.get("candidate"):
                    continue
                row = indexed.get(ev["candidate"])
                if (
                    not row
                    or working_id(row) != cid
                    or slot(record, row["term"]) is not part
                    or (ev["kind"] == "text" and not valid_evidence(ev, row))
                ):
                    blockers.append(
                        f"「{record['name']}」存在与候选 {ev['candidate']} 归属不符的证据"
                    )
    for row in links:
        old = row["concept"]
        cid = working_id(row)
        publish_status = row["proposed"] or row["status"]
        if row["proposed"]:
            if (
                row["correction_base"] != work.base
                or row["status"] != "published"
                or old not in selected
            ):
                blockers.append(f"{describe(row)} 更正草稿与基准版本不一致")
            if any(
                matches(e, row)
                for part in [
                    records.get(old, {}),
                    *records.get(old, {}).get("forms", []),
                ]
                for e in part.get("evidence", [])
            ):
                blockers.append(f"{describe(row)} 仍有原归属证据，请核对 {old}")
        if publish_status in ("draft", "published"):
            if not bound(records.get(cid), row) or (
                publish_status == "draft" and cid not in selected
            ):
                blockers.append(
                    f"{describe(row)} 在 {cid} 缺少匹配的概念、写法、草稿或原文证据"
                )
            publish_status = "published"
        elif publish_status not in ("hold", "excluded") or cid:
            blockers.append(f"{describe(row)} 更正去向无效")
        if row["status"] == "draft" or row["proposed"] or old in selected:
            before = state(
                row["status"],
                old,
                work.published if row["status"] == "published" else records,
            )
            after = state(publish_status, cid, records)
            action = (
                "publish_correction"
                if row["proposed"]
                else ("publish" if row["status"] == "draft" else "retain")
            )
            change = occurrence(row, before, after, action)
            change["revision"] = row["revision"]
            work.changes.append(change)


@router.get("/publish/preview")
def preview_publication(lib: str, ids: list[str] | None = Query(default=None)):
    with database() as con:
        return publication(Workspace(con, lib), publication_ids(ids))


@router.post("/publish/preview")
def preview_selected(lib: str, body: PublishSelection):
    return preview_publication(lib, body.ids)


@router.post("/publish")
def publish(lib: str, body: Publish):
    ids = publication_ids(body.ids)
    operation = ["publish", nonempty(body.actor, "操作人"), body.note]
    if ids is not None:
        operation.append(ids)
    with database(True) as con:
        saved = receipt(con, lib, body, operation)
        if saved:
            return saved
        work = Workspace(con, lib)
        plan = publication(work, ids)
        check_token(body, work, plan["token"])
        if plan["blockers"]:
            conflict("；".join(plan["blockers"][:5]))
        if not plan["diffs"]:
            conflict("当前没有草稿变更")
        version = plan["version"]
        changes = {d["id"]: d["after"] for d in plan["diffs"]}
        con.execute(
            "INSERT INTO versions VALUES(?,?,?,?,?)",
            (
                lib,
                version,
                now(),
                pack(list((work.published | changes).values())),
                pack(list(changes)),
            ),
        )
        for change in plan["items"]:
            if change["action"] == "retain":
                continue
            key = change["id"]
            after = change["after"]
            con.execute(
                "UPDATE candidates SET status=?,concept=? WHERE id=?",
                (after["status"], after["concept"], key),
            )
            con.execute("DELETE FROM candidate_corrections WHERE candidate=?", (key,))
            log_event(
                con,
                key,
                change["action"],
                "publish",
                body.actor,
                body.note,
                change["before"],
                after,
                version,
            )
            if after["status"] != "published":
                con.execute(
                    "INSERT INTO version_candidates VALUES(?,?,?,?,?)",
                    (lib, version, key, None, after["status"]),
                )
        con.execute(
            """INSERT INTO version_candidates SELECT library,?,id,concept,status FROM candidates
            WHERE library=? AND status='published'""",
            (version, lib),
        )
        con.execute("UPDATE libraries SET version=? WHERE id=?", (version, lib))
        con.executemany(
            "DELETE FROM drafts WHERE library=? AND concept=?",
            ((lib, cid) for cid in changes),
        )
        # Remaining corrections were disjoint from this release. Their published
        # endpoints are unchanged, so they can still be edited or cancelled.
        con.execute(
            """UPDATE candidate_corrections SET base=? WHERE base=?
               AND candidate IN (SELECT id FROM candidates WHERE library=?)""",
            (version, work.base, lib),
        )
        return remember(
            con,
            lib,
            body,
            operation,
            dict(
                version=version,
                changes=list(changes),
                remaining=plan["remaining"],
                count=len(plan["items"]),
            ),
        )


def candidate_info(work, row):
    key = row["id"]
    con = work.con
    latest = con.execute(
        """SELECT source,action,actor,created,seq,
          json_extract(before_state,'$.concept') AS previous_concept,
          json_extract(before_state,'$.status') AS previous_status FROM candidate_events
        WHERE candidate=? ORDER BY seq DESC LIMIT 1""",
        (key,),
    ).fetchone()
    correction = con.execute(
        "SELECT * FROM candidate_corrections WHERE candidate=?", (key,)
    ).fetchone()
    published = row["status"] == "published"
    target = ref((work.published if published else work.records).get(row["concept"]))
    return dict(
        revision=latest["seq"] if latest else 0,
        last_event=dict(latest) if latest else None,
        target=target,
        base=work.base,
        correction=state(
            correction["status"], correction["concept"], work.records, True
        )
        if correction
        else None,
    )


@router.get("/candidates/{key}/history")
def history(lib: str, key: str):
    with database() as con:
        candidate_source(con, lib, key)
        items = []
        for row in con.execute(
            "SELECT * FROM candidate_events WHERE candidate=? ORDER BY seq DESC", (key,)
        ):
            items.append(
                dict(
                    revision=row["seq"],
                    source=row["source"],
                    action=row["action"],
                    actor=row["actor"],
                    note=row["note"],
                    before=json.loads(row["before_state"]),
                    after=json.loads(row["after_state"]),
                    version=row["version"],
                    created=row["created"],
                    report=json.loads(row["report"]) if row["report"] else None,
                )
            )
        return dict(items=items)


@router.get("/versions/{version}/candidates")
def version_candidates(lib: str, version: str, candidate: str = ""):
    with database() as con:
        records = {r["id"]: r for r in snapshot(con, lib, version)}
        rows = con.execute(
            """SELECT v.candidate AS id,c.term,c.document,c.code,c.start,c.end,v.concept,v.status
            FROM version_candidates v JOIN candidates c ON c.id=v.candidate
            WHERE v.library=? AND v.version=? AND (?='' OR v.candidate=?) ORDER BY c.term,c.id""",
            (lib, version, candidate, candidate),
        )
        return [dict(row, target=ref(records.get(row["concept"]))) for row in rows]


@router.get("/drafts")
def draft_list(lib: str):
    with database() as con:
        work = Workspace(con, lib)
        related = {cid: [] for cid in work.drafts}
        for row in con.execute(LINKS, (lib,)):
            for cid in {row["concept"], working_id(row)} & related.keys():
                related[cid].append(
                    dict(
                        id=row["id"],
                        term=row["term"],
                        code=row["code"],
                        start=row["start"],
                        status=row["status"],
                        correction=bool(row["proposed"]),
                    )
                )
        return dict(
            base=work.base,
            items=[
                dict(
                    id=cid,
                    before=work.published.get(cid),
                    after=record,
                    candidates=related[cid],
                )
                for cid, record in work.drafts.items()
            ],
        )


def run_discard(lib, body, preview):
    operation = ["discard", body.ids, body.actor, body.note]
    ids = set(body.ids)
    if len(ids) != len(body.ids):
        raise HTTPException(422, "不能重复选择同一草稿")
    with database(True) as con:
        if not preview:
            saved = receipt(con, lib, body, operation)
            if saved:
                return saved
        work = Workspace(con, lib)
        token = "discard-" + work.signature(operation)
        if not preview:
            check_token(body, work, token)
        if not ids <= work.drafts.keys():
            conflict("草稿清单已经变化，请刷新后重新选择")
        diffs = [
            dict(id=cid, before=work.drafts[cid], after=work.published.get(cid))
            for cid in body.ids
        ]
        blockers = []
        for row in con.execute(LINKS, (lib,)).fetchall():
            linked = {row["concept"], working_id(row)} - {None}
            if not linked & ids:
                continue
            key = row["id"]
            if row["proposed"]:
                if linked - ids:
                    names = "、".join(
                        f"「{work.records.get(k, {}).get('name', k)}」{k}"
                        for k in linked - ids
                    )
                    blockers.append(
                        f"{describe(row)} 的更正还涉及 {names}，请一并选择或先取消该更正"
                    )
                    continue
                action = "cancel"
                before = state(row["proposed"], row["destination"], work.records, True)
                after = state("published", row["concept"], work.published)
            elif row["status"] == "draft":
                action = "discard"
                before = state("draft", row["concept"], work.records)
                after = state("hold", None, work.records)
            else:
                continue
            work.changes.append(occurrence(row, before, after, action))
        if preview:
            return dict(
                base=work.base,
                token=token,
                items=work.changes,
                diffs=diffs,
                warnings=[],
                blockers=blockers,
            )
        if blockers:
            conflict(blockers[0])
        for change in work.changes:
            key = change["id"]
            if change["action"] == "cancel":
                con.execute(
                    "DELETE FROM candidate_corrections WHERE candidate=?", (key,)
                )
            else:
                con.execute(
                    "UPDATE candidates SET status='hold',concept=NULL WHERE id=?",
                    (key,),
                )
            log_event(
                con,
                key,
                change["action"],
                "manual",
                body.actor,
                body.note,
                change["before"],
                change["after"],
                work.base,
            )
        con.executemany(
            "DELETE FROM drafts WHERE library=? AND concept=?",
            [(lib, cid) for cid in ids],
        )
        return remember(
            con, lib, body, operation, dict(count=len(ids), affected=len(work.changes))
        )


@router.post("/drafts/discard/preview")
def preview_discard(lib: str, body: Discard):
    return run_discard(lib, body, True)


@router.post("/drafts/discard")
def discard(lib: str, body: SaveDiscard):
    return run_discard(lib, body, False)
