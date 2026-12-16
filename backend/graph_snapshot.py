"""Assemble an immutable task export for graph views and experiment provenance."""

import json

from fastapi import HTTPException


def graph_snapshot(
    con,
    task,
    document="",
    concept="",
    predicate="",
    mapping_status="",
    extraction_method="",
):
    t = con.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone()
    if not t:
        raise KeyError("记录不存在")
    if t["kind"] != "graph":
        raise HTTPException(422, "请选择图谱任务")
    nodes, mentions, relations, evidence, documents = {}, {}, [], {}, {}
    observations, candidates = [], []
    for row in con.execute(
        """SELECT td.document,td.name,td.graph,d.digest,d.corpus_version,d.number FROM task_docs td JOIN document_sources d ON d.id=td.document
            WHERE td.task=? AND td.status='complete'""",
        (task,),
    ):
        if document and document != row["document"]:
            continue
        graph = json.loads(row["graph"])
        documents[row["document"]] = {
            "name": row["name"],
            "digest": row["digest"],
            "corpus_version": row["corpus_version"],
            "number": row["number"],
        }
        nodes.update({n["id"]: n for n in graph["nodes"]})
        mentions.update({m["id"]: m for m in graph["mentions"]})
        relations.extend(graph["relations"])
        observations.extend(graph.get("table_observations", []))
        candidates.extend(graph.get("relation_candidates", []))
        evidence.update(graph["evidence"])
    filtered = concept or predicate or mapping_status or extraction_method
    if filtered:
        relations = [
            r
            for r in relations
            if (
                not concept
                or any(
                    concept in (r[side], nodes[r[side]].get("class_concept"))
                    for side in ("subject", "object")
                )
            )
            and (
                not predicate
                or predicate
                in (
                    r["predicate"],
                    r.get("raw_predicate"),
                    r.get("ontology_predicate"),
                    r.get("ontology_predicate_name"),
                )
            )
            and (not mapping_status or mapping_status == r.get("mapping_status"))
            and (
                not extraction_method or extraction_method == r.get("extraction_method")
            )
        ]
        referenced = {n for r in relations for n in (r["subject"], r["object"])}
        if concept:
            referenced.add(concept)
        nodes = {k: v for k, v in nodes.items() if k in referenced}
        mentions = {k: v for k, v in mentions.items() if v["node"] in referenced}
        locations = {v["document"] + "/" + v["unit"] for v in mentions.values()}
        for m in mentions.values():
            locations.update(m.get("context", []))
        for r in relations:
            locations.update([r["evidence"], *r.get("context", [])])
        evidence = {k: v for k, v in evidence.items() if k in locations}
    data = {
        "task": task,
        "version": t["version"],
        "library": t["library"],
        "config": json.loads(t["config"]),
        "documents": documents,
        "nodes": list(nodes.values()),
        "mentions": list(mentions.values()),
        "relations": relations,
        "evidence": evidence,
    }
    if observations and not filtered:
        data["table_observations"] = observations
    if candidates and not filtered:
        data["relation_candidates"] = candidates
    return data
