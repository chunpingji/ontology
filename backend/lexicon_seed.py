"""One-time setup and explicit recovery of the bundled dictionaries."""

import json
import logging
from pathlib import Path

from .documents import ROOT, digest
from .standards import lexicon_rows
from .store import initialize, pack
from .vocabulary import archive_source, save_edition

MANIFEST = Path(__file__).with_name("data") / "lexicons.json"
SOURCE_DIR = ROOT / "lexicons"
log = logging.getLogger(__name__)


def install(con, *, create, strict=False):
    """On upgrade never create editions, change settings or replace a source."""
    bundle = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for item in bundle["lexicons"]:
        key, name = item["id"], item["file"]
        current = con.execute(
            """SELECT e.id FROM lexicons l JOIN lexicon_editions e ON e.lexicon=l.id
            WHERE l.id=? AND l.domain IS NULL AND l.library IS NULL AND l.layer=?
            ORDER BY e.number DESC LIMIT 1""",
            (key, item["layer"]),
        ).fetchone()
        if not current and not create:
            continue
        rule = bundle["defaults"][item["defaults"]]
        if current:
            # Preserve the pre-migration fallback even if its file is unavailable.
            set_defaults(con, item, current["id"], rule)
        try:
            path = (SOURCE_DIR / name).resolve()
            if path.parent != SOURCE_DIR.resolve():
                raise ValueError("预置词表必须位于词表目录内")
            data = path.read_bytes()
            if digest(data.replace(b"\r\n", b"\n")) != item["sha256_lf"]:
                raise ValueError(f"{name} 与预置清单的 SHA-256 不一致")
        except (OSError, ValueError) as exc:
            if strict:
                raise
            log.warning("未导入预置词表 %s，保留数据库现状：%s", key, exc)
            continue
        rows = list(lexicon_rows(name, data, item["parser"]))
        payload = pack(rows)
        sha = digest(payload.encode())
        if current:
            # Only attach bytes to an exact historical match, never to the latest by guess.
            match = con.execute(
                "SELECT id,origin FROM lexicon_editions WHERE lexicon=? AND digest=?",
                (key, sha),
            ).fetchone()
            if not match or json.loads(match["origin"]).get("file") != name:
                log.warning("未找到与 %s 匹配的历史版本，跳过原件补录", name)
                continue
            edition = match["id"]
        else:
            con.execute(
                "INSERT INTO lexicons VALUES(?,?,?,NULL,NULL,?)",
                (key, item["name"], item["layer"], item["description"]),
            )
            edition = save_edition(
                con,
                key,
                len(rows),
                payload,
                sha,
                dict(file=name, source=item["description"]),
            )
            set_defaults(con, item, edition, rule)
        archive_source(con, edition, name, data, item["parser"], item.get("asset"))


def set_defaults(con, item, edition, rule):
    con.execute(
        """INSERT OR IGNORE INTO lexicon_defaults(lexicon,edition,domains,keywords,parser)
        VALUES(?,?,?,?,?)""",
        (
            item["id"],
            edition,
            pack(rule["domains"]),
            pack(rule["keywords"]),
            pack(item["parser"]),
        ),
    )


if __name__ == "__main__":
    initialize(install_lexicons=True)
    print("预置词表检查完成。")
