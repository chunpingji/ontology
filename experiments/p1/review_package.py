"""Prepare an opt-in P1 review package without connecting to a workbench."""

import argparse
import hashlib
import json
from pathlib import Path


def prepare(folder):
    run = json.loads((folder / "run.json").read_text("utf8"))
    summary = json.loads((folder / "summary.json").read_text("utf8"))
    content = (folder / "results.jsonl").read_bytes()
    if hashlib.sha256(content).hexdigest() != summary["results_sha256"]:
        raise ValueError("实验结果摘要与运行汇总不一致")
    metadata = {
        k: run[k]
        for k in (
            "source",
            "corpus_version",
            "digest",
            "graph",
            "task",
            "version",
            "identity",
            "qwen_model",
            "decider_model",
        )
    }
    metadata["results_sha256"] = summary["results_sha256"]
    rows = []
    for line in content.splitlines():
        for row in json.loads(line)["rows"]:
            if row.get("kind") == "novel" and row.get("decision") == "accept":
                rows.append(
                    {
                        k: row[k]
                        for k in (
                            "id",
                            "document",
                            "corpus_version",
                            "unit",
                            "evidence",
                            "segment",
                            "method",
                            "subject",
                            "object",
                            "predicate",
                            "predicate_start",
                            "predicate_end",
                            "polarity",
                            "modality",
                            "qualifiers",
                            "conditions",
                            "kind",
                            "decision",
                        )
                    }
                )
    if not rows or len(rows) != summary["decisions"]["accept"]:
        raise ValueError("无可导出候选或数量与运行汇总不一致")
    return {"schema": "p1-review-v1", "metadata": metadata, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package = prepare(args.run)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "p1-review.json"
    path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", "utf8")
    print(path, len(package["rows"]))
