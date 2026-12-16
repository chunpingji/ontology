import re
from xml.etree import ElementTree
from zipfile import ZipFile

from .documents import ROOT, SAMPLE, read_units
from .store import now, pack, save_candidate, store_document, store_units

PATENT = "https://patentimages.storage.googleapis.com/1b/59/d3/16723dcb2b0fc4/CN101590028B.pdf"
SOURCE = "包含妥洛特罗的水凝胶贴剂及其制备方法 · CN101590028B"
EXCERPT = "图2是本发明水凝胶贴剂加入透皮促渗剂前后人皮肤体外渗透曲线图"


def form(text, language, kind, evidence=None):
    return dict(text=text, language=language, type=kind, evidence=evidence or [])


def concept(id, name, en, kind, definition, forms=()):
    return dict(
        id=id, name=name, en=en, type=kind, definition=definition, forms=list(forms)
    )


def catalog(glossary_source=None):
    patent = [
        dict(
            kind="text",
            source=SOURCE,
            location="PDF 第 5 页 · 附图说明 [0030]",
            text=EXCERPT,
            start=EXCERPT.index("透皮促渗剂"),
            end=EXCERPT.index("透皮促渗剂") + 5,
            url=PATENT + "#page=5",
        ),
        dict(
            kind="image",
            source=SOURCE,
            location="PDF 第 12 页 · 图 2",
            image="/api/assets/patent-figure",
            url=PATENT + "#page=12",
            text="图 2 · 加入透皮促渗剂前后的人皮肤体外渗透曲线",
        ),
    ]
    glossary = []
    if glossary_source:
        glossary.append(
            dict(
                kind="text",
                source=glossary_source,
                location="项目药学词表 · 第 5 行",
                text="药动学\tNOUN",
                start=0,
                end=3,
                url="/api/assets/glossary",
            )
        )
    return [
        concept(
            "C-0107",
            "透皮吸收促进剂",
            "transdermal penetration enhancer",
            "辅料",
            "用于促进药物经皮吸收的制剂辅料。",
            [
                form("透皮促渗剂", "中文", "同义词", patent),
                form("penetration enhancer", "英文", "简称"),
            ],
        ),
        concept(
            "C-0018",
            "经皮吸收",
            "percutaneous absorption",
            "生理过程",
            "物质通过皮肤进入体内的过程。",
            [form("transdermal absorption", "英文", "同义词")],
        ),
        concept(
            "C-0029",
            "药代动力学",
            "pharmacokinetics",
            "学科",
            "研究药物在体内的吸收、分布、代谢与排泄。",
            [form("药动学", "中文", "简称", glossary), form("PK", "英文", "缩写")],
        ),
        concept(
            "C-0031",
            "丙酮酸激酶",
            "pyruvate kinase",
            "酶",
            "参与糖酵解过程的酶。",
            [form("PK", "英文", "缩写")],
        ),
        concept(
            "C-0042",
            "生物利用度",
            "bioavailability",
            "药代指标",
            "活性成分进入体循环的程度和速度。",
            [form("F", "语言无关", "符号")],
        ),
        concept(
            "C-0055",
            "消除半衰期",
            "elimination half-life",
            "药代参数",
            "体内药物量减少一半所需的时间。",
            [form("t½", "语言无关", "符号"), form("t1/2", "语言无关", "符号变体")],
        ),
        concept(
            "C-0062",
            "羧酸代谢产物",
            "carboxylic acid metabolite",
            "代谢产物",
            "含有羧酸基团的代谢产物。",
        ),
        concept(
            "C-0080",
            "血药浓度",
            "plasma drug concentration",
            "药代指标",
            "血浆中药物的浓度。",
            [form("药物血浆浓度", "中文", "同义词")],
        ),
    ]


def historical_terms(path):
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(path) as archive:
        strings = [
            "".join(s.itertext())
            for s in ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
        ]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet3.xml"))
        for row in sheet.findall(".//s:row", ns):
            if int(row.get("r")) < 5:
                continue
            values = {}
            for cell in row.findall("s:c", ns):
                value = cell.findtext("s:v", namespaces=ns)
                if value is not None:
                    col = re.sub(r"\d", "", cell.get("r"))
                    values[col] = strings[int(value)] if cell.get("t") == "s" else value
            if values.get("A") and values.get("N") and values.get("H", "").isdigit():
                yield (
                    values["A"],
                    values["N"],
                    int(values["H"]),
                    values.get("C", ""),
                    values.get("B", ""),
                )


def seed(con):
    con.executemany(
        "INSERT INTO domains VALUES(?,?)",
        [("vet", "兽药研发与注册"), ("qc", "质量控制")],
    )
    con.execute("INSERT INTO tenants VALUES('hz','和知研究院')")
    con.executemany(
        "INSERT INTO teams VALUES(?,?,?)",
        [("terms", "hz", "术语研究组"), ("reg", "hz", "注册事务组")],
    )
    con.executemany(
        "INSERT INTO members VALUES(?,?,?,?)",
        [
            ("u1", "terms", "林言", "领域专家"),
            ("u2", "terms", "赵明", "知识工程师"),
            ("u3", "reg", "周宁", "领域专家"),
        ],
    )
    glossary = con.execute(
        "SELECT name FROM lexicon_sources WHERE asset='glossary'"
    ).fetchone()
    libraries = [
        ("research", "vet", "研发术语库", "v1.2.0", catalog(glossary and glossary[0])),
        (
            "regulatory",
            "vet",
            "注册法规词库",
            "v1.0.0",
            [
                concept(
                    "REG-001",
                    "注册申请",
                    "registration application",
                    "注册事项",
                    "向监管部门申请产品注册。",
                    [form("申请注册", "中文", "其他写法")],
                )
            ],
        ),
        (
            "quality",
            "qc",
            "质控术语库",
            "v1.0.0",
            [
                concept(
                    "QC-001",
                    "检出限",
                    "limit of detection",
                    "分析指标",
                    "方法可检测到的最低水平。",
                    [form("LOD", "英文", "缩写")],
                )
            ],
        ),
    ]
    for lib, domain, name, version, records in libraries:
        con.execute(
            "INSERT INTO libraries VALUES(?,?,?,?)", (lib, domain, name, version)
        )
        con.execute(
            "INSERT INTO versions VALUES(?,?,?,?,?)",
            (lib, version, now(), pack(records), pack([r["id"] for r in records])),
        )
    if not SAMPLE.exists():
        return
    data = SAMPLE.read_bytes()
    doc = store_document(con, "research", SAMPLE.name, data)
    units = {u.code: u for u in read_units(SAMPLE.name, data)}
    store_units(con, doc, units.values())

    def imported(seq, name, occurrences):
        task = f"D-{seq:03}"
        con.execute(
            """INSERT INTO tasks(seq,id,kind,library,version,name,mode,config,status,created,finished)
            VALUES(?,?,'discovery','research','v1.2.0',?,'imported','{}','complete',?,?)""",
            (seq, task, name, now(), now()),
        )
        con.execute(
            "INSERT INTO task_docs VALUES(?,?,?,'complete',NULL,NULL)",
            (task, doc, SAMPLE.name),
        )
        for i, (term, code, start, kind, method) in enumerate(occurrences):
            u = units.get(code)
            if (
                u
                and u.text[start : start + len(term)] != term
                and u.text.count(term) == 1
            ):
                start = u.text.index(term)
            if u and start >= 0 and u.text[start : start + len(term)] == term:
                lang = "中文" if re.search(r"[\u3400-\u9fff]", term) else "英文"
                save_candidate(
                    con,
                    task,
                    "research",
                    doc,
                    code,
                    start,
                    start + len(term),
                    term,
                    lang,
                    1 / (i + 1),
                    method,
                    {"type": kind},
                )

    archive = next((ROOT / "outputs").rglob("*xhigh*术语识别.xlsx"), None)
    if archive:
        imported(20, "历史术语识别 · 累计词表", historical_terms(archive))
    examples = [
        ("经皮给药", "P40", "给药途径"),
        ("浇泼剂", "P40", "剂型"),
        ("喷剂", "P40", "剂型"),
        ("滴剂", "P40", "剂型"),
        ("驱虫药", "P42", "药物类别"),
        ("作用机制", "T1R1C3", "属性"),
    ]
    imported(
        21,
        "立项依据术语发现",
        [(w, c, units[c].text.find(w), t, "原文审校样例") for w, c, t in examples],
    )
