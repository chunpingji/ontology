"""Time P0 separately from inference. Only a read-only SQLite connection is opened."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

from .propose import T028, WORK, fingerprint, save, sources


def run(folder, graph_path, db_path):
    from backend import nlp, semantic

    frozen, docs = sources(graph_path)
    cfg = frozen["config"]
    with closing(
        sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    ) as con:
        records = json.loads(
            con.execute(
                "SELECT snapshot FROM versions WHERE library=? AND version=?",
                (frozen["library"], frozen["version"]),
            ).fetchone()[0]
        )
    semantic.annotate(records, cfg["type_catalog"])
    [document] = frozen["documents"]
    version = frozen["documents"][document]["corpus_version"]
    times = {}
    others = {}
    for source, units in docs.items():
        times[source] = []
        for _ in range(3):
            t = perf_counter()
            if source == "sample":
                graph = nlp.graph(
                    document,
                    units,
                    records,
                    cfg["relations"],
                    extraction_mode="hybrid",
                    corpus_version=version,
                    open_ie_version="3",
                    ontology=cfg["ontology"],
                )
            else:
                graph = nlp.graph(
                    source, units, [], [], extraction_mode="open", open_ie_version="3"
                )
            times[source].append(perf_counter() - t)
            if source == "sample":
                for field in (
                    "nodes",
                    "mentions",
                    "relations",
                    "evidence",
                    "table_observations",
                    "relation_candidates",
                ):
                    if graph[field] != frozen[field]:
                        raise ValueError(f"T-028 复跑不一致 {field}")
            else:
                if others.setdefault(source, graph) != graph:
                    raise ValueError(f"{source} 复跑不一致")
        print(source, times[source], flush=True)
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "graphs.json", others)
    save(
        folder / "baseline.json",
        {"sample": T028, "others": fingerprint(others), "seconds": times},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="只读复跑 P0 和独立集，测量图谱计算耗时"
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("--graph", type=Path, default=WORK / "T-028-p0-live.json")
    parser.add_argument("--db", type=Path, default=WORK / "workbench.sqlite3")
    args = parser.parse_args()
    run(args.folder, args.graph, args.db)
