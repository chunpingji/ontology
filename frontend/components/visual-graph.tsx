"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Download,
  FileText,
  Maximize2,
  Minimize2,
  Network,
} from "lucide-react";
import { Feedback, Pager, SearchBox, usePages } from "./shared";
import {
  go,
  useData,
  type Graph,
  type Mention,
  type Relation,
  type RelationCandidate,
  type TableObservation,
} from "@/lib/api";
import {
  bindingLabel,
  highlights,
  sourceUrl,
  type Highlight,
  type Source,
} from "@/lib/graph";
import "./graph.css";
import PredicateFeedback from "./predicate-feedback";

const methods = {
  rule: "规则抽取",
  ontology: "本体引导",
  open_ie: "开放抽取",
  table: "表格抽取",
};
const mappings = {
  unmapped: "未映射",
  mapped: "已映射",
  needs_review: "映射待核",
};
const outcomes = { pending: "待核", accepted: "已入图", excluded: "已排除" };
const predicateSources = {
  text: "正文原词",
  header: "表头原文",
  structure: "表格结构归纳",
};

const GraphCanvas = dynamic(() => import("./graph-canvas"), {
  ssr: false,
  loading: () => <Feedback text="正在载入关系图谱…" />,
});
const GraphDocument = dynamic(() => import("./graph-document"), {
  ssr: false,
  loading: () => <Feedback text="正在载入原文…" />,
});

type Tab =
  "map" | "relations" | "mentions" | "unlinked" | "tables" | "candidates";
type Row = Relation | RelationCandidate | Mention | TableObservation;
function rowId(row: Row) {
  return "id" in row ? row.id : [...row.row_headers, row.evidence].join("|");
}
function painted(text: string, marks: Highlight[], excerpt = false) {
  const start = excerpt ? Math.max(0, (marks[0]?.start ?? 0) - 36) : 0;
  const end = excerpt
    ? Math.min(
        text.length,
        Math.max(start + 124, (marks.at(-1)?.end ?? 0) + 30),
      )
    : text.length;
  let last = start;
  return (
    <>
      {start > 0 ? "…" : ""}
      {marks.map(({ start: a, end: b, role }) => {
        const before = text.slice(last, a);
        last = b;
        return (
          <span key={role + a}>
            {before}
            <mark className={"evidence-" + role}>{text.slice(a, b)}</mark>
          </span>
        );
      })}
      {text.slice(last, end)}
      {end < text.length ? "…" : ""}
    </>
  );
}

function PlainFile({
  name,
  url,
  source,
  marks,
  locate,
}: {
  name: string;
  url: string;
  source?: Source;
  marks: Highlight[];
  locate: number;
}) {
  const [lines, setLines] = useState<string[]>();
  const [error, setError] = useState("");
  const selected = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const abort = new AbortController();
    fetch(url, { signal: abort.signal })
      .then((r) => {
        if (!r.ok) throw new Error();
        return r.text();
      })
      .then((text) => setLines(text.split(/\r\n?|\n/)))
      .catch(() => {
        if (!abort.signal.aborted) setError("无法载入文本原件");
      });
    return () => abort.abort();
  }, [url]);
  useEffect(() => {
    selected.current?.scrollIntoView({ block: "center" });
  }, [source, lines, locate]);
  return (
    <div className="graph-file">
      <div className="graph-filebar">
        <FileText size={16} />
        <a href={url} download>
          {name}
          <Download size={14} />
        </a>
      </div>
      <div className="graph-lines">
        {!lines ? (
          <Feedback error={error} />
        ) : (
          lines.map((line, i) =>
            source?.unit === "P" + i ? (
              <div key={i} ref={selected} data-current>
                {painted(line, marks)}
              </div>
            ) : (
              <div key={i}>{line}</div>
            ),
          )
        )}
      </div>
      <div className="graph-filefoot">
        <span>{source?.location}</span>TXT · 只读
      </div>
    </div>
  );
}

export function GraphResults({
  id,
  revision,
}: {
  id: string;
  revision: number;
}) {
  const { data, error } = useData<Graph>(
    "/tasks/" + encodeURIComponent(id) + "/graph",
    revision,
  );
  if (!data) return <Feedback error={error} />;
  return <Explorer data={data} />;
}

function Explorer({ data }: { data: Graph }) {
  const [tab, setTab] = useState<Tab>("map");
  const [query, setQuery] = useState("");
  const [predicate, filterBy] = useState("");
  const [scope, filterScope] = useState("");
  const [doc, selectDoc] = useState("");
  const [choice, select] = useState("");
  const [coordinate, showCell] = useState("");
  const [locate, jump] = useState(0);
  const [expanded, expand] = useState(false);
  const [mobileFile, openFile] = useState(false);
  const pages = usePages(10);
  const nodes = useMemo(
    () => new Map(data.nodes.map((n) => [n.id, n])),
    [data.nodes],
  );
  const mentions = useMemo(
    () => new Map(data.mentions.map((m) => [m.id, m])),
    [data.mentions],
  );
  const documents = Object.entries(data.documents);
  const label = (id: string) =>
    nodes.get(id)?.display_name ?? nodes.get(id)?.name ?? id;
  function resource(id: string) {
    return bindingLabel(nodes.get(id)?.ontology_binding);
  }
  const cell = (key: string) => data.evidence[key]?.text ?? "";
  const normalized = query.trim().toLocaleLowerCase();
  const unlinked = useMemo(
    () => data.mentions.filter((m) => !m.concept),
    [data],
  );
  const predicates = useMemo(
    () => Array.from(new Set(data.relations.map((r) => r.predicate))),
    [data],
  );
  const isRelation = tab === "map" || tab === "relations";
  const candidates = useMemo(
    () =>
      (data.relation_candidates || []).filter(
        (c) =>
          (!doc || data.evidence[c.evidence]?.document === doc) &&
          [
            c.unit,
            c.subject?.text,
            c.predicate,
            c.object?.text,
            c.reason,
            c.stage,
            c.polarity,
            c.modality,
            ...c.sources,
            c.condition?.text,
            c.attempted_subject,
            c.attempted_object,
            data.evidence[c.evidence]?.text,
          ]
            .join(" ")
            .toLocaleLowerCase()
            .includes(normalized),
      ),
    [data, doc, normalized],
  );
  const reasons = useMemo(() => {
    const counts = new Map<string, number>();
    for (const c of candidates) {
      if (scope && c.status !== scope) continue;
      counts.set(c.reason, (counts.get(c.reason) ?? 0) + 1);
      if (c.stage === "subject_phrase")
        counts.set(
          "主语短语校验失败",
          (counts.get("主语短语校验失败") ?? 0) + 1,
        );
    }
    return [...counts].sort((a, b) => b[1] - a[1]);
  }, [candidates, scope]);
  const rels = useMemo(
    () =>
      data.relations.filter(
        (r) =>
          (!doc || doc === data.evidence[r.evidence]?.document) &&
          (!predicate || r.predicate === predicate) &&
          (!scope ||
            r.mapping_status === scope ||
            r.extraction_method === scope) &&
          [
            nodes.get(r.subject)?.name,
            nodes.get(r.subject)?.display_name,
            nodes.get(r.subject)?.class_name,
            nodes.get(r.object)?.class_name,
            r.reference?.text,
            nodes.get(r.subject)?.ontology_binding?.resource_id,
            nodes.get(r.subject)?.ontology_binding?.class_name,
            nodes.get(r.object)?.ontology_binding?.resource_id,
            nodes.get(r.object)?.ontology_binding?.class_name,
            r.predicate,
            r.raw_predicate,
            r.ontology_predicate_name,
            r.ontology_predicate,
            nodes.get(r.object)?.name,
            nodes.get(r.object)?.display_name,
            mentions.get(r.subject_mention || "")?.text,
            mentions.get(r.object_mention || "")?.text,
            r.polarity,
            r.modality,
            data.evidence[r.evidence]?.unit,
          ]
            .join(" ")
            .toLocaleLowerCase()
            .includes(normalized),
      ),
    [data, nodes, mentions, doc, predicate, normalized, scope],
  );
  const items = useMemo<Row[]>(() => {
    if (tab === "map" || tab === "relations") return rels;
    if (tab === "candidates")
      return candidates.filter(
        (c) =>
          (!scope || c.status === scope) &&
          (!predicate ||
            c.reason === predicate ||
            (predicate === "主语短语校验失败" && c.stage === "subject_phrase")),
      );
    if (tab === "tables")
      return (data.table_observations || []).filter(
        (o) =>
          (!doc || doc === data.evidence[o.evidence]?.document) &&
          [
            o.reason,
            ...[...o.row_headers, ...o.column_headers, o.evidence].flatMap(
              (k) => [data.evidence[k]?.unit, data.evidence[k]?.text],
            ),
          ]
            .join(" ")
            .toLocaleLowerCase()
            .includes(normalized),
      );
    return (tab === "unlinked" ? unlinked : data.mentions).filter(
      (m) =>
        (!doc || doc === m.document) &&
        [
          m.text,
          m.unit,
          nodes.get(m.node)?.name,
          nodes.get(m.node)?.type,
          m.link_reason,
          m.reference?.text,
        ]
          .join(" ")
          .toLocaleLowerCase()
          .includes(normalized),
    );
  }, [
    tab,
    rels,
    candidates,
    scope,
    predicate,
    data,
    doc,
    normalized,
    unlinked,
    nodes,
  ]);
  const total = items.length;
  const page = Math.min(pages.page, Math.max(1, Math.ceil(total / pages.size)));
  const start = (page - 1) * pages.size;
  const visible = items.slice(start, start + pages.size);
  const active = items.findIndex((item) => rowId(item) === choice);
  const index =
    active >= 0 &&
    (tab === "map" || Math.floor(active / pages.size) === page - 1)
      ? active
      : start;
  const row = items[index];
  const candidate = row && "stage" in row ? row : undefined;
  const relation =
    row && "predicate" in row && !("stage" in row) ? row : undefined;
  const mention = row && "node" in row ? row : undefined;
  const observation = row && "row_headers" in row ? row : undefined;
  const target = mention
    ? mention.document + "/" + mention.unit
    : (relation?.evidence ?? candidate?.evidence ?? observation?.evidence);
  const related = observation
    ? [...observation.row_headers, ...observation.column_headers]
    : (relation?.context ?? candidate?.context ?? mention?.context);
  const key = coordinate && related?.includes(coordinate) ? coordinate : target;
  const source = key ? data.evidence[key] : undefined;
  const marks = useMemo(
    () =>
      source ? highlights(source, mentions, relation, mention, candidate) : [],
    [source, mentions, relation, mention, candidate],
  );
  const detail = relation ?? candidate;
  const fileId = source?.document || doc || documents[0]?.[0];
  const file = data.documents[fileId];
  const fileProps = file && {
    name: file.name,
    url: sourceUrl(data.library, fileId),
    source,
    marks,
    locate,
  };
  function reset() {
    pages.reset();
    select("");
    showCell("");
  }
  function change(next: Tab) {
    if (next === tab) return;
    if (!isRelation || (next !== "map" && next !== "relations")) {
      reset();
      filterScope(
        next === "candidates" &&
          data.relation_candidates?.some(
            (c) =>
              c.status === "pending" &&
              (!doc || data.evidence[c.evidence]?.document === doc),
          )
          ? "pending"
          : "",
      );
      setQuery("");
      filterBy("");
    } else if (row) {
      select(rowId(row));
      pages.setPage(Math.floor(index / pages.size) + 1);
    }
    setTab(next);
  }
  function pick(id: string) {
    const i = items.findIndex((r) => rowId(r) === id);
    if (i < 0) return;
    select(id);
    pages.setPage(Math.floor(i / pages.size) + 1);
    showCell("");
    jump((v) => v + 1);
  }
  function search(text: string) {
    const q = text.toLocaleLowerCase();
    const found = data.relations.some(
      (r) =>
        (!doc || doc === data.evidence[r.evidence]?.document) &&
        [
          label(r.subject),
          label(r.object),
          r.predicate,
          r.raw_predicate,
          r.ontology_predicate_name,
          mentions.get(r.subject_mention || "")?.text,
          mentions.get(r.object_mention || "")?.text,
        ].some((t) => t?.toLocaleLowerCase().includes(q)),
    );
    setTab(found ? "map" : "mentions");
    reset();
    filterScope("");
    filterBy("");
    setQuery(text);
    openFile(false);
  }
  function goTo(key = "") {
    showCell(key);
    expand(false);
    openFile(true);
    jump((v) => v + 1);
  }
  const tabs: [Tab, string, number?][] = [
    ["map", "关系图谱"],
    ["relations", "关系断言", data.relations.length],
  ];
  if (data.relation_candidates?.length)
    tabs.push(["candidates", "抽取诊断", data.relation_candidates.length]);
  tabs.push(
    ["mentions", "实体提及", data.mentions.length],
    ["unlinked", "未链接", unlinked.length],
  );
  if (data.table_observations?.length)
    tabs.push(["tables", "表格记录", data.table_observations.length]);
  const mode =
    tab === "relations"
      ? "关系断言"
      : tab === "candidates"
        ? "抽取诊断"
        : tab === "tables"
          ? "表格记录"
          : "实体提及";
  return (
    <div
      className="graph-explorer"
      data-expanded={expanded}
      data-mobile-file={mobileFile}
    >
      <div className="graph-mobile">
        <button aria-pressed={!mobileFile} onClick={() => openFile(false)}>
          <Network />
          图谱与结果
        </button>
        <button
          aria-pressed={mobileFile}
          onClick={() => {
            openFile(true);
            jump((v) => v + 1);
          }}
        >
          <FileText />
          文档原文
        </button>
      </div>
      <div className="graph-reader">
        {fileProps ? (
          /\.docx$/i.test(file.name) ? (
            <GraphDocument key={fileId} {...fileProps} search={search} />
          ) : (
            <PlainFile key={fileId} {...fileProps} />
          )
        ) : (
          <Feedback text="没有可预览的原件" />
        )}
      </div>
      <div className="graph-right">
        <div className="graph-tabbar">
          <nav aria-label="图谱结果视图">
            {tabs.map(([id, title, n]) => (
              <button
                key={id}
                aria-pressed={tab === id}
                onClick={() => change(id)}
                title={id === "unlinked" ? "未链接 / 待消歧" : title}
              >
                {id === "map" && <Network size={16} />} {title}
                {n != null && <small>{n}</small>}
              </button>
            ))}
          </nav>
          <button
            className="graph-expand"
            aria-label={expanded ? "恢复双栏" : "展开结果"}
            title={expanded ? "恢复双栏" : "展开结果"}
            onClick={() => expand((v) => !v)}
          >
            {expanded ? <Minimize2 /> : <Maximize2 />}
          </button>
        </div>
        <div className="graph-filters">
          <SearchBox
            value={query}
            onChange={(q) => {
              setQuery(q);
              if (tab === "candidates") filterBy("");
              reset();
            }}
            hint={
              isRelation
                ? "搜索实体或关系"
                : tab === "candidates"
                  ? "搜索段落、谓词或原因"
                  : tab === "tables"
                    ? "搜索表头、内容或坐标"
                    : "搜索提及写法"
            }
          />
          {tab === "candidates" && (
            <>
              <select
                aria-label="候选处理结果"
                value={scope}
                onChange={(e) => {
                  filterScope(e.target.value);
                  filterBy("");
                  reset();
                }}
              >
                <option value="">全部结果 · {candidates.length}</option>
                {Object.entries(outcomes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v} · {candidates.filter((c) => c.status === k).length}
                  </option>
                ))}
              </select>
              <select
                aria-label="候选处理原因"
                value={predicate}
                onChange={(e) => {
                  filterBy(e.target.value);
                  reset();
                }}
              >
                <option value="">全部原因</option>
                {reasons.map(([k, n]) => (
                  <option key={k} value={k}>
                    {k} · {n}
                  </option>
                ))}
              </select>
            </>
          )}
          {isRelation && (
            <select
              value={predicate}
              aria-label="筛选关系"
              onChange={(e) => {
                filterBy(e.target.value);
                reset();
              }}
            >
              <option value="">全部关系</option>
              {predicates.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          )}
          {isRelation && data.config.domain && (
            <select
              aria-label="来源与映射"
              value={scope}
              onChange={(e) => {
                filterScope(e.target.value);
                reset();
              }}
            >
              <option value="">来源与映射</option>
              <optgroup label="抽取方式">
                {Object.entries(methods).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </optgroup>
              <optgroup label="本体映射">
                {Object.entries(mappings).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </optgroup>
            </select>
          )}
          {documents.length > 1 && (
            <select
              value={doc}
              aria-label="筛选文档"
              onChange={(e) => {
                selectDoc(e.target.value);
                if (tab === "candidates") filterBy("");
                reset();
              }}
            >
              <option value="">全部文档</option>
              {documents.map(([id, f]) => (
                <option value={id} key={id}>
                  {f.name}
                </option>
              ))}
            </select>
          )}
        </div>
        {!row ? (
          <div className="graph-empty">
            <Network size={32} />
            <p>
              {query || predicate || doc || scope
                ? "没有匹配的记录。"
                : isRelation
                  ? "未抽取到关系，可查看实体提及。"
                  : "暂无记录"}
            </p>
            {query || predicate || doc || scope ? (
              <button
                className="text-link"
                onClick={() => {
                  reset();
                  setQuery("");
                  filterBy("");
                  filterScope("");
                  selectDoc("");
                }}
              >
                清除筛选
              </button>
            ) : (
              isRelation && (
                <button
                  className="text-link"
                  onClick={() => change("mentions")}
                >
                  查看实体提及
                </button>
              )
            )}
          </div>
        ) : tab === "map" && relation ? (
          <GraphCanvas
            rows={rels}
            allRows={data.relations}
            nodes={nodes}
            current={relation}
            pick={pick}
          />
        ) : (
          <div className="graph-list">
            <div
              className="table-scroll"
              key={JSON.stringify([
                tab,
                query,
                page,
                pages.size,
                doc,
                predicate,
              ])}
            >
              <table aria-label={mode}>
                <thead>
                  <tr>
                    {(isRelation
                      ? ["主语", "谓词", "宾语", "极性 · 语气"]
                      : candidate
                        ? ["位置", "候选表达", "结果", "处理原因"]
                        : observation
                          ? ["坐标", "行 / 列标题", "内容", "未生成关系的原因"]
                          : ["原文写法", "概念链接", "原文位置"]
                    ).map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {visible.map((item) => {
                    const id = rowId(item);
                    const text =
                      "node" in item
                        ? item.text
                        : "stage" in item
                          ? item.unit
                          : "predicate" in item
                            ? label(item.subject)
                            : data.evidence[item.evidence]?.unit;
                    return (
                      <tr
                        key={id}
                        data-selected={item === row}
                        onClick={() => pick(id)}
                      >
                        <td>
                          <button className="table-title">{text}</button>
                        </td>
                        {"stage" in item ? (
                          <>
                            <td className="graph-candidate-text">
                              {item.condition?.measurement
                                ? item.condition.text
                                : (item.subject?.text ?? "…")}{" "}
                              {item.polarity === "否定" && (
                                <strong>〔否定〕</strong>
                              )}
                              <b>{item.predicate}</b> {item.object?.text ?? "…"}
                              <small>
                                {[item.polarity, item.modality, ...item.sources]
                                  .filter(Boolean)
                                  .join(" · ")}
                              </small>
                            </td>
                            <td>
                              <span
                                className="graph-decision"
                                data-status={item.status}
                              >
                                {outcomes[item.status]}
                              </span>
                            </td>
                            <td>
                              {item.reason}
                              {item.also_accepted && (
                                <small>同处谓词另有关系入图</small>
                              )}
                            </td>
                          </>
                        ) : "predicate" in item ? (
                          <>
                            <td>
                              {item.predicate}
                              {item.extraction_method && (
                                <small>
                                  {methods[item.extraction_method]} ·{" "}
                                  {item.ontology_predicate_name ||
                                    (item.mapping_status &&
                                      mappings[item.mapping_status])}
                                </small>
                              )}
                            </td>
                            <td>{label(item.object)}</td>
                            <td>
                              {item.polarity} · {item.modality}
                            </td>
                          </>
                        ) : "node" in item ? (
                          <>
                            <td>
                              {item.local_code
                                ? item.role + " · " + label(item.node)
                                : item.concept
                                  ? label(item.concept)
                                  : item.choices.length
                                    ? "待消歧"
                                    : "未链接"}
                            </td>
                            <td>
                              <code>{item.unit}</code>
                            </td>
                          </>
                        ) : (
                          <>
                            <td>
                              {item.row_headers.map(cell).join(" / ")}
                              <small>
                                {item.column_headers.map(cell).join(" / ")}
                              </small>
                            </td>
                            <td>{cell(item.evidence)}</td>
                            <td>{item.reason}</td>
                          </>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pager
              data={{ total, page, page_size: pages.size }}
              pages={pages}
              label="图谱结果分页"
            />
          </div>
        )}
        {row && source && (
          <section
            className="graph-evidence"
            aria-label="原文证据"
            aria-live="polite"
          >
            <div className="graph-evidence-title">
              <button
                className="graph-locate"
                onClick={() => goTo(key)}
                title="在原文中定位"
              >
                <Crosshair size={15} />
                原文证据 <code>{source.unit}</code>
              </button>
              {detail?.polarity && (
                <span
                  className="graph-mode"
                  data-warning={
                    detail.modality === "计划" ||
                    detail.polarity === "否定" ||
                    detail.modality === "推测" ||
                    detail.modality === "条件"
                  }
                >
                  {detail.polarity} · {detail.modality}
                </span>
              )}
              {(relation || candidate?.status === "pending") && (
                <button
                  className="text-link"
                  onClick={() =>
                    go(
                      "graph-review",
                      data.config.domain || "",
                      data.task,
                      relation?.id || candidate?.id || "",
                    )
                  }
                >
                  审核此条
                </button>
              )}
              {relation?.raw_predicate && data.config.domain && (
                <PredicateFeedback
                  key={relation.id}
                  domain={data.config.domain}
                  task={data.task}
                  relation={relation}
                  triple={[
                    label(relation.subject),
                    relation.raw_predicate,
                    label(relation.object),
                  ].join(" → ")}
                />
              )}
              {tab === "map" && (
                <div className="graph-tools">
                  <button
                    aria-label="上一条关系"
                    title="上一条关系"
                    disabled={index === 0}
                    onClick={() => pick(rowId(items[index - 1]))}
                  >
                    <ChevronLeft />
                  </button>
                  <span>
                    {index + 1} / {total}
                  </span>
                  <button
                    aria-label="下一条关系"
                    title="下一条关系"
                    disabled={index + 1 >= total}
                    onClick={() => pick(rowId(items[index + 1]))}
                  >
                    <ChevronRight />
                  </button>
                </div>
              )}
            </div>
            {candidate && (
              <div className="graph-diagnosis">
                <b>{outcomes[candidate.status]}</b> · {candidate.reason}
                {candidate.attempted_subject && (
                  <span> 主语片段「{candidate.attempted_subject}」</span>
                )}
                {candidate.attempted_object && (
                  <span> 宾语片段「{candidate.attempted_object}」</span>
                )}
                {candidate.condition && (
                  <span> 条件「{candidate.condition.text}」</span>
                )}
              </div>
            )}
            {relation && (
              <div className="graph-triple">
                <strong>{label(relation.subject)}</strong>
                <span>
                  {relation.predicate}
                  <ArrowRight size={15} />
                </span>
                <strong>{label(relation.object)}</strong>
                {relation.extraction_method && relation.mapping_status && (
                  <small
                    className="graph-mapping"
                    data-state={relation.mapping_status}
                  >
                    {methods[relation.extraction_method]} ·{" "}
                    {mappings[relation.mapping_status]}
                    {relation.ontology_predicate_name &&
                      "「" + relation.ontology_predicate_name + "」"}
                    {relation.mapping_language &&
                      (relation.mapping_language === "en"
                        ? " · 英文"
                        : " · 中文")}
                    {relation.mapping_reason && " · " + relation.mapping_reason}
                  </small>
                )}
              </div>
            )}
            {mention && (
              <div className="graph-mention">
                <b>{mention.text}</b> · {nodes.get(mention.node)?.type}　
                {mention.concept
                  ? (nodes.get(mention.node)?.class_name ??
                    label(mention.concept))
                  : mention.choices.map(label).join(" / ")}
                {resource(mention.node) && " · " + resource(mention.node)}
                {mention.link_reason && <small> · {mention.link_reason}</small>}
                {mention.reference && (
                  <small>
                    {" "}
                    · {mention.reference.reason}「{mention.reference.text}」
                  </small>
                )}
              </div>
            )}
            {observation && <p>{observation.reason}，仅保留表格证据。</p>}
            {detail && (
              <div className="graph-diagnosis">
                {detail.predicate_source === "structure" &&
                  "谓词由表格结构归纳 "}
                {detail.inherited && "沿用前一分句的主语 "}
                {detail.reference && (
                  <span>
                    {detail.reference.reason} ·{" "}
                    {data.evidence[detail.reference.evidence]?.unit}「
                    {detail.reference.text}」{" "}
                  </span>
                )}
                {detail.qualifiers?.map((q) => (
                  <span key={q.start}>限定「{q.text}」 </span>
                ))}
                {(candidate?.condition?.measurement
                  ? [candidate.condition.measurement]
                  : detail.measurements
                )?.map((m) => (
                  <span key={m.start}>
                    量值 {m.operator} {m.value} {m.unit} {m.scope}{" "}
                  </span>
                ))}
              </div>
            )}
            {related?.length && target ? (
              <div className="graph-cells">
                {[...related, target].map((k) => (
                  <button
                    key={k}
                    aria-pressed={key === k}
                    onClick={() => goTo(k)}
                  >
                    <code>{data.evidence[k].unit}</code> {cell(k)}
                  </button>
                ))}
              </div>
            ) : (
              <p className="graph-quote" key={rowId(row)}>
                {painted(source.text, marks, true)}
              </p>
            )}
            {relation && (
              <div className="graph-offsets">
                {[relation.subject, relation.object].map((id, i) => {
                  const node = nodes.get(id);
                  return (
                    node?.class_name && (
                      <span key={id + "-concept"}>
                        {i ? "宾语" : "主语"}关联概念「{node.class_name}」
                      </span>
                    )
                  );
                })}
                {relation.raw_predicate && (
                  <span>
                    {relation.predicate_source
                      ? predicateSources[relation.predicate_source]
                      : "原文"}
                    「{relation.raw_predicate}」
                  </span>
                )}
                {[relation.subject, relation.object].map(
                  (id, i) =>
                    resource(id) && (
                      <span key={id}>
                        {i ? "宾语" : "主语"}
                        {resource(id)}
                      </span>
                    ),
                )}
                {[relation.subject_mention, relation.object_mention]
                  .map((id) => id && mentions.get(id))
                  .map(
                    (m) =>
                      m && (
                        <span key={m.id}>
                          {m.text} [{m.start}, {m.end})
                        </span>
                      ),
                  )}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
