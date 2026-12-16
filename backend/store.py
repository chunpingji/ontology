import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .documents import ROOT, digest


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def uid(prefix):
    return prefix + "-" + uuid4().hex[:16]


@contextmanager
def database(write=False):
    path = Path(
        os.environ.get("WORKBENCH_DB", ROOT / ".workbench" / "workbench.sqlite3")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.commit()
    finally:
        con.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS domains(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS libraries(id TEXT PRIMARY KEY, domain TEXT REFERENCES domains, name TEXT NOT NULL, version TEXT NOT NULL, UNIQUE(domain,name));
CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants, name TEXT NOT NULL, UNIQUE(tenant,name));
CREATE TABLE IF NOT EXISTS members(id TEXT PRIMARY KEY, team TEXT REFERENCES teams, name TEXT NOT NULL, role TEXT NOT NULL, UNIQUE(team,name));
CREATE TABLE IF NOT EXISTS versions(library TEXT REFERENCES libraries, version TEXT, created TEXT NOT NULL, snapshot TEXT NOT NULL, changes TEXT NOT NULL, PRIMARY KEY(library,version));
CREATE TABLE IF NOT EXISTS drafts(library TEXT REFERENCES libraries, concept TEXT, payload TEXT NOT NULL, PRIMARY KEY(library,concept));
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, library TEXT REFERENCES libraries, name TEXT, digest TEXT, content BLOB, UNIQUE(library,digest));
CREATE TABLE IF NOT EXISTS evidence_images(library TEXT REFERENCES libraries, digest TEXT, media_type TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(library,digest));
CREATE TABLE IF NOT EXISTS units(document TEXT REFERENCES documents, code TEXT, location TEXT, text TEXT NOT NULL, PRIMARY KEY(document,code));
CREATE TABLE IF NOT EXISTS tasks(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, kind TEXT, library TEXT REFERENCES libraries, version TEXT, name TEXT, mode TEXT, config TEXT, status TEXT, created TEXT, finished TEXT, error TEXT, owner TEXT, lease REAL DEFAULT 0, FOREIGN KEY(library,version) REFERENCES versions(library,version));
CREATE TABLE IF NOT EXISTS task_docs(task TEXT REFERENCES tasks(id), document TEXT REFERENCES documents, name TEXT, status TEXT, error TEXT, graph TEXT, PRIMARY KEY(task,document));
CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY, library TEXT REFERENCES libraries, document TEXT, code TEXT, start INTEGER, end INTEGER, term TEXT, language TEXT, status TEXT DEFAULT 'pending', concept TEXT, UNIQUE(document,code,start,end), FOREIGN KEY(document,code) REFERENCES units(document,code));
CREATE TABLE IF NOT EXISTS definition_suggestions(id TEXT PRIMARY KEY, library TEXT NOT NULL REFERENCES libraries, candidate TEXT REFERENCES candidates, name TEXT NOT NULL, semantic_type TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_candidates(task TEXT REFERENCES tasks(id), candidate TEXT REFERENCES candidates, score REAL, method TEXT, advice TEXT, PRIMARY KEY(task,candidate));
CREATE INDEX IF NOT EXISTS task_scope ON tasks(library,kind,seq DESC);
CREATE INDEX IF NOT EXISTS candidate_scope ON candidates(library,status);
CREATE TABLE IF NOT EXISTS candidate_ai_reviews(candidate TEXT PRIMARY KEY REFERENCES candidates, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidate_events(
    seq INTEGER PRIMARY KEY, candidate TEXT NOT NULL REFERENCES candidates,
    action TEXT NOT NULL, source TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL,
    before_state TEXT NOT NULL, after_state TEXT NOT NULL, version TEXT NOT NULL,
    created TEXT NOT NULL, report TEXT
);
CREATE INDEX IF NOT EXISTS candidate_history ON candidate_events(candidate,seq);
CREATE TABLE IF NOT EXISTS candidate_corrections(
    candidate TEXT PRIMARY KEY REFERENCES candidates, base TEXT NOT NULL,
    status TEXT NOT NULL, concept TEXT
);
CREATE TABLE IF NOT EXISTS version_candidates(
    library TEXT, version TEXT, candidate TEXT REFERENCES candidates, concept TEXT,
    status TEXT NOT NULL, PRIMARY KEY(library,version,candidate),
    FOREIGN KEY(library,version) REFERENCES versions(library,version)
);
CREATE TABLE IF NOT EXISTS review_receipts(
    library TEXT REFERENCES libraries, token TEXT, request_hash TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(library,token)
);
CREATE INDEX IF NOT EXISTS candidate_sources ON task_candidates(candidate,task);
CREATE TABLE IF NOT EXISTS task_reuse(task TEXT PRIMARY KEY REFERENCES tasks(id), source TEXT NOT NULL REFERENCES tasks(id));
CREATE TABLE IF NOT EXISTS fact_imports(
    batch TEXT PRIMARY KEY, task TEXT NOT NULL, document TEXT NOT NULL,
    actor TEXT NOT NULL REFERENCES members, created TEXT NOT NULL,
    metadata TEXT NOT NULL, proposals TEXT NOT NULL,
    FOREIGN KEY(task,document) REFERENCES task_docs(task,document)
);
CREATE INDEX IF NOT EXISTS fact_import_scope ON fact_imports(task,document);
CREATE TABLE IF NOT EXISTS fact_reviews(
    fact TEXT NOT NULL, revision INTEGER NOT NULL, task TEXT NOT NULL, document TEXT NOT NULL,
    source TEXT NOT NULL, reference TEXT NOT NULL, batch TEXT REFERENCES fact_imports,
    actor TEXT NOT NULL REFERENCES members, created TEXT NOT NULL, note TEXT NOT NULL,
    action TEXT NOT NULL, original TEXT NOT NULL, snapshot TEXT NOT NULL,
    PRIMARY KEY(fact,revision), FOREIGN KEY(task,document) REFERENCES task_docs(task,document)
);
CREATE INDEX IF NOT EXISTS fact_review_scope ON fact_reviews(task,document);
CREATE TABLE IF NOT EXISTS fact_annotations(
    domain TEXT NOT NULL REFERENCES domains, evidence TEXT NOT NULL, revision INTEGER NOT NULL,
    actor TEXT NOT NULL REFERENCES members, created TEXT NOT NULL, note TEXT NOT NULL,
    group_key TEXT, group_name TEXT, role TEXT NOT NULL, sources TEXT NOT NULL,
    PRIMARY KEY(domain,evidence,revision)
);
CREATE TABLE IF NOT EXISTS modeling_events(
    domain TEXT NOT NULL REFERENCES domains, category TEXT NOT NULL CHECK(category IN ('suggestion','set')),
    id TEXT NOT NULL, revision INTEGER NOT NULL, action TEXT NOT NULL,
    actor TEXT NOT NULL REFERENCES members, created TEXT NOT NULL, note TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(domain,category,id,revision)
);
CREATE TABLE IF NOT EXISTS predicate_feedback(
    id TEXT PRIMARY KEY, domain TEXT NOT NULL REFERENCES domains,
    task TEXT NOT NULL REFERENCES tasks(id), relation TEXT NOT NULL,
    proposal TEXT NOT NULL, created TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','published')),
    reviewer TEXT REFERENCES members, review_note TEXT, reviewed TEXT,
    publisher TEXT REFERENCES members, published TEXT, version INTEGER,
    UNIQUE(domain,version)
);
CREATE UNIQUE INDEX IF NOT EXISTS predicate_open_proposal
    ON predicate_feedback(task,relation) WHERE status IN ('pending','approved');
CREATE INDEX IF NOT EXISTS predicate_scope ON predicate_feedback(domain,created);
CREATE TABLE IF NOT EXISTS feedback_returns(
    id TEXT PRIMARY KEY REFERENCES predicate_feedback, expert TEXT REFERENCES members,
    created TEXT NOT NULL, note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ontology_changes(
    id TEXT PRIMARY KEY, domain TEXT NOT NULL REFERENCES domains,
    resource TEXT NOT NULL, proposal TEXT NOT NULL, created TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','published')),
    reviewer TEXT REFERENCES members, reviewed TEXT, review_note TEXT,
    publisher TEXT REFERENCES members, published TEXT, version INTEGER,
    returned TEXT, UNIQUE(domain,version)
);
CREATE UNIQUE INDEX IF NOT EXISTS ontology_open_change
    ON ontology_changes(domain,resource) WHERE status IN ('pending','approved');
CREATE INDEX IF NOT EXISTS ontology_scope ON ontology_changes(domain,created);
CREATE TABLE IF NOT EXISTS semantic_types(
    id TEXT PRIMARY KEY, domain TEXT NOT NULL REFERENCES domains, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS semantic_scope ON semantic_types(domain);
CREATE TABLE IF NOT EXISTS type_events(
    seq INTEGER PRIMARY KEY, type_id TEXT NOT NULL REFERENCES semantic_types,
    action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL,
    snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS type_checks(
    seq INTEGER PRIMARY KEY, type_id TEXT NOT NULL REFERENCES semantic_types,
    signature TEXT NOT NULL, created TEXT NOT NULL, payload TEXT NOT NULL,
    UNIQUE(type_id,signature)
);
CREATE TABLE IF NOT EXISTS type_assignments(
    candidate TEXT PRIMARY KEY REFERENCES candidates, type_id TEXT NOT NULL REFERENCES semantic_types
);
CREATE TABLE IF NOT EXISTS migrations(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS lexicons(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, layer TEXT NOT NULL,
    domain TEXT REFERENCES domains, library TEXT REFERENCES libraries,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lexicon_editions(
    id TEXT PRIMARY KEY, lexicon TEXT NOT NULL REFERENCES lexicons, number INTEGER NOT NULL,
    digest TEXT NOT NULL, created TEXT NOT NULL, entry_count INTEGER NOT NULL,
    payload TEXT NOT NULL, origin TEXT NOT NULL, UNIQUE(lexicon,number), UNIQUE(lexicon,digest)
);
CREATE TABLE IF NOT EXISTS lexicon_settings(
    domain TEXT NOT NULL REFERENCES domains, lexicon TEXT NOT NULL REFERENCES lexicons,
    edition TEXT NOT NULL REFERENCES lexicon_editions, enabled INTEGER NOT NULL,
    suppress INTEGER NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(domain,lexicon)
);
CREATE TABLE IF NOT EXISTS lexicon_defaults(
    lexicon TEXT PRIMARY KEY REFERENCES lexicons, edition TEXT NOT NULL REFERENCES lexicon_editions,
    domains TEXT NOT NULL, keywords TEXT NOT NULL, parser TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lexicon_sources(
    edition TEXT PRIMARY KEY REFERENCES lexicon_editions, name TEXT NOT NULL,
    digest TEXT NOT NULL, content BLOB NOT NULL, parser TEXT NOT NULL, asset TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS standard_versions(
    id TEXT PRIMARY KEY, source TEXT NOT NULL, release TEXT NOT NULL, name TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE, created TEXT NOT NULL, content BLOB NOT NULL,
    units INTEGER NOT NULL, edition TEXT REFERENCES lexicon_editions, UNIQUE(source,release)
);
CREATE TABLE IF NOT EXISTS standard_units(
    version TEXT NOT NULL REFERENCES standard_versions, code TEXT NOT NULL, location TEXT NOT NULL,
    text TEXT NOT NULL, PRIMARY KEY(version,code)
);
CREATE TABLE IF NOT EXISTS term_proposals(
    id TEXT PRIMARY KEY, library TEXT NOT NULL REFERENCES libraries, term TEXT NOT NULL,
    category TEXT NOT NULL, evidence TEXT NOT NULL, model TEXT NOT NULL, created TEXT NOT NULL,
    status TEXT NOT NULL, actor TEXT, reviewed TEXT, edition TEXT REFERENCES lexicon_editions,
    UNIQUE(library,term,evidence)
);
CREATE INDEX IF NOT EXISTS proposal_scope ON term_proposals(library,status);
CREATE TABLE IF NOT EXISTS corpus_files(
    id TEXT PRIMARY KEY, domain TEXT NOT NULL REFERENCES domains, title TEXT NOT NULL,
    category TEXT NOT NULL, source TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1, updated TEXT NOT NULL, UNIQUE(id,domain)
);
CREATE INDEX IF NOT EXISTS corpus_scope ON corpus_files(domain,archived);
CREATE TABLE IF NOT EXISTS corpus_versions(
    id TEXT PRIMARY KEY, domain TEXT NOT NULL, asset TEXT NOT NULL,
    number INTEGER NOT NULL, document TEXT NOT NULL UNIQUE REFERENCES documents,
    digest TEXT NOT NULL, created TEXT NOT NULL, note TEXT NOT NULL, error TEXT,
    UNIQUE(domain,digest), UNIQUE(asset,number),
    FOREIGN KEY(asset,domain) REFERENCES corpus_files(id,domain)
);
CREATE TABLE IF NOT EXISTS corpus_units(
    version TEXT NOT NULL REFERENCES corpus_versions, code TEXT NOT NULL,
    location TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY(version,code)
);
CREATE VIEW IF NOT EXISTS document_sources AS
    SELECT d.id,d.library,d.name,d.digest,coalesce(d.content,original.content) AS content,
           v.id AS corpus_version,v.number,v.asset,l.domain,f.archived
    FROM documents d JOIN libraries l ON l.id=d.library
    LEFT JOIN corpus_versions v ON v.digest=d.digest AND v.domain=l.domain
    LEFT JOIN documents original ON original.id=v.document
    LEFT JOIN corpus_files f ON f.id=v.asset;
"""


def initialize(*, install_lexicons=False):
    from .seed import seed
    from .semantic import import_labels
    from .corpus import import_existing, index_originals

    with database() as con:
        con.commit()
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
    with database(True) as con:
        fresh = not con.execute("SELECT 1 FROM domains LIMIT 1").fetchone()
        first_install = con.execute(
            "INSERT OR IGNORE INTO migrations VALUES('lexicon-sources-v1')"
        ).rowcount
        if first_install or install_lexicons:
            from .lexicon_seed import install

            install(con, create=fresh or install_lexicons, strict=install_lexicons)
        if fresh:
            seed(con)
        if con.execute(
            "INSERT OR IGNORE INTO migrations VALUES('semantic-labels-v1')"
        ).rowcount:
            import_labels(con)
        if con.execute(
            "INSERT OR IGNORE INTO migrations VALUES('domain-corpus-v1')"
        ).rowcount:
            import_existing(con)
        if con.execute(
            "INSERT OR IGNORE INTO migrations VALUES('corpus-units-v1')"
        ).rowcount:
            index_originals(con)
        if con.execute(
            "INSERT OR IGNORE INTO migrations VALUES('candidate-history-v1')"
        ).rowcount:
            # Only the current published ownership can be inferred on upgrade.
            con.execute("""INSERT INTO version_candidates
                SELECT c.library,l.version,c.id,c.concept,c.status FROM candidates c
                JOIN libraries l ON l.id=c.library WHERE c.status='published'""")
            for row in con.execute(
                "SELECT candidate,payload FROM candidate_ai_reviews"
            ):
                report = json.loads(row["payload"])
                con.execute(
                    """INSERT INTO candidate_events
                    (candidate,action,source,actor,note,before_state,after_state,version,created,report)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (
                        row["candidate"],
                        report["action"],
                        "ai",
                        report["model"],
                        "历史 AI 审校",
                        pack({"status": "pending", "concept": None}),
                        pack(
                            {
                                "status": "hold"
                                if report["action"] == "hold"
                                else "draft",
                                "concept": report["concept"],
                            }
                        ),
                        report["version"],
                        report["created"],
                        row["payload"],
                    ),
                )


def snapshot(con, library, version):
    row = con.execute(
        "SELECT snapshot FROM versions WHERE library=? AND version=?",
        (library, version),
    ).fetchone()
    if row is None:
        raise KeyError("词库版本不存在")
    return json.loads(row[0])


def store_document(con, library, name, content):
    sha = digest(content)
    doc = uid("F")
    con.execute(
        "INSERT OR IGNORE INTO documents VALUES(?,?,?,?,?)",
        (doc, library, name, sha, content),
    )
    return con.execute(
        "SELECT id FROM documents WHERE library=? AND digest=?", (library, sha)
    ).fetchone()[0]


def store_units(con, document, units):
    con.executemany(
        "INSERT OR IGNORE INTO units VALUES(?,?,?,?)",
        ((document, u.code, u.location, u.text) for u in units),
    )


def candidate_source(con, lib, candidate):
    row = con.execute(
        """SELECT c.*,u.text,u.location,d.name AS source,d.digest,d.corpus_version,d.number,d.asset,d.domain FROM candidates c
        JOIN units u ON u.document=c.document AND u.code=c.code JOIN document_sources d ON d.id=c.document
        WHERE c.id=? AND c.library=?""",
        (candidate, lib),
    ).fetchone()
    if not row:
        raise KeyError("候选不存在")
    return row


def review_catalog_state(con, lib):
    version = con.execute("SELECT version FROM libraries WHERE id=?", (lib,)).fetchone()
    if version is None:
        raise KeyError("词库不存在")
    drafts = dict(
        con.execute("SELECT concept,payload FROM drafts WHERE library=?", (lib,))
    )
    return version[0], drafts


def effective_concepts(con, lib, version, drafts):
    records = {r["id"]: r for r in snapshot(con, lib, version)}
    records.update({cid: json.loads(payload) for cid, payload in drafts.items()})
    return records


def evidence_image_data(con, lib, sha):
    row = con.execute(
        "SELECT media_type,content FROM evidence_images WHERE library=? AND digest=?",
        (lib, sha),
    ).fetchone()
    if not row:
        raise KeyError("原图不存在")
    return row["media_type"], row["content"]


def save_candidate(
    con, task, library, document, code, start, end, term, lang, score, method, advice
):
    key = f"{document}/{code}/{start}/{end}"
    candidate = "K-" + digest(key.encode())[:24]
    con.execute(
        """INSERT OR IGNORE INTO candidates(id,library,document,code,start,end,term,language)
        VALUES(?,?,?,?,?,?,?,?)""",
        (candidate, library, document, code, start, end, term, lang),
    )
    con.execute(
        "INSERT OR REPLACE INTO task_candidates VALUES(?,?,?,?,?)",
        (task, candidate, score, method, pack(advice)),
    )
