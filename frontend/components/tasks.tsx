"use client";

import { useEffect, useState } from "react";
import { AiReviewResult } from "./ai-review-result";
import {
  ArrowLeft,
  ArrowRight,
  ClipboardList,
  Download,
  FileText,
  ListChecks,
  Plus,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Feedback,
  Pager,
  Panel,
  Quote,
  SearchBox,
  Status,
  usePages,
} from "./shared";
import type { Lexicons } from "./vocabulary";
import { GraphResults } from "./visual-graph";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import { CorpusPicker, type CorpusVersion } from "./corpus";
import {
  go,
  message,
  params,
  post,
  stamp,
  useData,
  type Candidate,
  type Candidates,
  type Detail,
  type Library,
  type Notify,
  type Paged,
  type Task,
  type Versions,
} from "@/lib/api";

export function TaskList({
  lib,
  kind,
  active,
  revision,
}: {
  lib: string;
  kind: "discovery" | "graph";
  active: boolean;
  revision: number;
}) {
  const pages = usePages(),
    [q, setQ] = useState(""),
    [status, setStatus] = useState("");
  const path =
    "/libraries/" +
    lib +
    "/tasks?" +
    params({ kind, q, status, page: pages.page, page_size: pages.size });
  const { data, error } = useData<Paged<Task>>(
    active ? path : null,
    revision,
    active,
  );
  const graph = kind === "graph";
  return (
    <section
      className="list-pane"
      hidden={!active}
      aria-label={graph ? "抽取任务" : "发现任务"}
    >
      <div className="heading">
        <h2>{graph ? "抽取任务" : "发现任务"}</h2>
        {data && <small>{data.total} 个任务</small>}
      </div>
      <div className="toolbar">
        <SearchBox
          hint="搜索任务名称或编号"
          value={q}
          onChange={(v) => {
            setQ(v);
            pages.reset();
          }}
        />
        <select
          aria-label="任务状态"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            pages.reset();
          }}
        >
          <option value="">全部状态</option>
          <option value="queued">排队中</option>
          <option value="running">处理中</option>
          <option value="complete">已完成</option>
          <option value="failed">失败</option>
        </select>
      </div>
      {!data ? (
        <Feedback error={error} />
      ) : (
        <>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>任务名称 / 编号</th>
                  <th>状态</th>
                  <th>文档进度</th>
                  {!graph && <th>候选数</th>}
                  <th>参考版本</th>
                  <th>提交时间</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.items.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <button
                        className="table-title"
                        onClick={() => go(graph ? "graph-task" : "task", t.id)}
                      >
                        {t.name}
                      </button>
                      <small>{t.id}</small>
                    </td>
                    <td>
                      <Status value={t.status} />
                    </td>
                    <td className="mono">
                      {t.completed} / {t.file_count}
                    </td>
                    {!graph && <td>{t.completed ? t.candidate_count : "—"}</td>}
                    <td>
                      <code>{t.version}</code>
                    </td>
                    <td className="mono">{stamp(t.created)}</td>
                    <td>
                      <button
                        className="text-link"
                        onClick={() => go(graph ? "graph-task" : "task", t.id)}
                      >
                        查看详情 <ArrowRight size={13} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!data.total && (
            <Feedback
              text={q || status ? "没有匹配的任务。" : "当前词库还没有任务。"}
            />
          )}
          <Pager data={data} pages={pages} label="任务列表分页" />
        </>
      )}
    </section>
  );
}

export function TaskForm({
  library,
  initial,
  kind,
  done,
}: {
  library: Library;
  initial: string;
  kind: "discovery" | "graph";
  done: (id: string) => void;
}) {
  const graph = kind === "graph",
    root = "/libraries/" + library.id;
  const corpus = useData<{
      items: { archived: number; versions: CorpusVersion[] }[];
    }>("/domains/" + library.domain + "/corpus"),
    docs = corpus.data?.items
      .filter((i) => !i.archived)
      .flatMap((i) => i.versions.filter((v) => !v.error)),
    versions = useData<Versions>(root + "/versions");
  const dictionaries = useData<Lexicons>(graph ? null : root + "/lexicons");
  const system = useData<{ relations: string[] }>("/health");
  const [name, setName] = useState(""),
    [version, setVersion] = useState("latest"),
    [mode, setMode] = useState("local"),
    [algorithm, setAlgorithm] = useState("cvalues");
  const [input, setInput] = useState("corpus"),
    [selected, select] = useState<string[]>(initial ? [initial] : []),
    [files, setFiles] = useState<File[]>([]);
  const [relations, setRelations] = useState<string[] | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [entityTypes, setEntityTypes] = useState<string[]>([]);
  const [extraction, setExtraction] = useState("hybrid");
  const [useLexicon, setUseLexicon] = useState(true);
  const [mapPredicates, setMapPredicates] = useState(true);
  const [useBindings, setUseBindings] = useState(true);
  const rulesEnabled = extraction === "hybrid" || extraction === "rules";
  const ontology = useData<{ predicates: { id: string }[]; version: number }>(
    graph
      ? "/domains/" + encodeURIComponent(library.domain) + "/predicates"
      : null,
  );
  const typeOptions = useData<{ semantic_types: string[] }>(
    graph
      ? root +
          "/concepts?" +
          params({ page_size: 1, version: version === "latest" ? "" : version })
      : null,
  );
  const useFiles = input === "files" || docs?.length === 0;
  const picked = docs?.filter((d) => selected.includes(d.id)) ?? [];
  const selectedNames = useFiles
    ? files.map((f) => f.name)
    : picked.map((d) => d.title + " · v" + d.number);
  const ruleList = relations ?? system.data?.relations ?? [];
  const back = () => go(graph ? "graph" : "tasks");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    if (!selectedNames.length) {
      setError("请选择至少一份输入文档");
      return;
    }
    if (graph && rulesEnabled && !ruleList.length) {
      setError("请选择关系类型");
      return;
    }
    const form = new FormData();
    form.append("name", name.trim());
    form.append("kind", kind);
    form.append("version", version);
    form.append("mode", mode);
    form.append("algorithm", algorithm);
    if (graph) {
      form.append("extraction_mode", extraction);
      form.append("use_lexicon", String(useLexicon));
      form.append("use_bindings", String(useLexicon && useBindings));
      form.append("map_predicates", String(mapPredicates));
      ruleList
        .filter((r) => rulesEnabled || r === "表格属性")
        .forEach((r) => form.append("relations", r));
    }
    if (graph) entityTypes.forEach((t) => form.append("entity_types", t));
    if (useFiles) files.forEach((f) => form.append("files", f));
    else picked.forEach(({ id }) => form.append("documents", id));
    setBusy(true);
    try {
      const t = await post<{ id: string }>(root + "/tasks", form);
      done(t.id);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button className="back" onClick={back}>
        <ArrowLeft size={15} />
        返回{graph ? "抽取" : "发现"}任务
      </button>
      <div className="hero">
        <div>
          <h1>{graph ? "新建抽取任务" : "提交发现任务"}</h1>
          <p>
            {library.name} ·{" "}
            {graph ? "文档实体、关系和证据定位" : "术语与写法发现"}
          </p>
        </div>
      </div>
      <div className="split">
        <form className="editor" onSubmit={submit}>
          <h2>任务配置</h2>
          <label>
            任务名称
            <Input
              required
              maxLength={160}
              value={name}
              placeholder={
                graph ? "例如，立项材料关系抽取" : "例如，立项依据术语发现"
              }
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <fieldset>
            <legend>输入来源</legend>
            <div className="choices">
              <label>
                <input
                  type="radio"
                  checked={!useFiles}
                  disabled={!docs?.length}
                  onChange={() => setInput("corpus")}
                />
                领域语料库
              </label>
              <label>
                <input
                  type="radio"
                  checked={useFiles}
                  onChange={() => setInput("files")}
                />
                本地文档
              </label>
            </div>
          </fieldset>
          {useFiles ? (
            <label>
              选择文档
              <Input
                type="file"
                multiple
                accept=".txt,.docx"
                onChange={(e) => setFiles(Array.from(e.target.files || []))}
              />
              <small>
                支持 UTF-8 TXT 和 DOCX。上传的文件会登记到领域语料库。
              </small>
            </label>
          ) : (
            <fieldset>
              <legend>语料文档</legend>
              {docs ? (
                <CorpusPicker
                  items={docs}
                  selected={selected}
                  choose={select}
                  disabled={busy}
                />
              ) : (
                <Feedback error={corpus.error} />
              )}
            </fieldset>
          )}
          <label>
            参考词库版本
            <select
              value={version}
              onChange={(e) => {
                setVersion(e.target.value);
                setEntityTypes([]);
              }}
            >
              <option value="latest">最新发布版（{library.version}）</option>
              {versions.data?.items.map((v) => (
                <option key={v.version}>{v.version}</option>
              ))}
            </select>
          </label>
          {!graph && (
            <details>
              <summary>
                专业词表 ·{" "}
                {dictionaries.data?.items.filter((i) => i.enabled).length ??
                  "…"}{" "}
                份启用
              </summary>
              {dictionaries.data ? (
                <>
                  <p>提交时固定版本。已发布概念的全部写法自动保护并排除。</p>
                  {dictionaries.data.items
                    .filter((i) => i.enabled)
                    .map((i) => (
                      <p key={i.id}>
                        {i.name} · v{i.number} ·{" "}
                        {i.suppress ? "保护并排除" : "分词保护"}
                      </p>
                    ))}
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => go("lexicons")}
                  >
                    配置专业词表
                  </button>
                </>
              ) : (
                <Feedback error={dictionaries.error} />
              )}
            </details>
          )}
          {graph && (
            <>
              <label>
                关系抽取方式
                <select
                  value={extraction}
                  onChange={(e) => {
                    setExtraction(e.target.value);
                    if (e.target.value === "ontology") setMapPredicates(true);
                  }}
                >
                  <option value="hybrid">
                    混合抽取 · 规则、本体与开放抽取
                  </option>
                  <option
                    value="ontology"
                    disabled={!ontology.data?.predicates.length}
                  >
                    本体引导 · 仅已发布谓词
                  </option>
                  <option value="open">开放抽取 · 从原句发现谓词</option>
                  <option value="rules">规则抽取 · 仅选定关系</option>
                </select>
              </label>
              <fieldset>
                <legend>语义辅助</legend>
                <div className="choices">
                  <label>
                    <input
                      type="checkbox"
                      checked={useLexicon}
                      onChange={(e) => {
                        setUseLexicon(e.target.checked);
                        setEntityTypes([]);
                      }}
                    />
                    词库辅助识别与链接
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      disabled={!useLexicon}
                      checked={useLexicon && useBindings}
                      onChange={(e) => setUseBindings(e.target.checked)}
                    />
                    使用概念的本体映射
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={mapPredicates}
                      disabled={extraction === "ontology"}
                      onChange={(e) => setMapPredicates(e.target.checked)}
                    />
                    使用已发布的本体谓词
                  </label>
                </div>
                <small>
                  {ontology.data?.predicates.length
                    ? "本领域已发布 " +
                      ontology.data.predicates.length +
                      " 个可用谓词。"
                    : ontology.data
                      ? "本领域暂无可用谓词，仍可使用规则或开放抽取。"
                      : ontology.error}
                  未映射关系保留原文证据。抽取不会自动更新本体。
                </small>
              </fieldset>
              <details>
                <summary>
                  实体类型 ·{" "}
                  {entityTypes.length ? entityTypes.join("、") : "全部"}
                </summary>
                <small>选择要保留的类型，留空时包含全部实体。</small>
                <div className="choices">
                  {[
                    ...new Set([
                      ...(useLexicon
                        ? typeOptions.data?.semantic_types || []
                        : []),
                      "未链接",
                      "待消歧",
                      "表格单元",
                    ]),
                  ].map((type) => (
                    <label key={type}>
                      <input
                        type="checkbox"
                        checked={entityTypes.includes(type)}
                        onChange={(e) =>
                          setEntityTypes(
                            e.target.checked
                              ? [...entityTypes, type]
                              : entityTypes.filter((t) => t !== type),
                          )
                        }
                      />
                      {type}
                    </label>
                  ))}
                </div>
              </details>
            </>
          )}
          {graph ? (
            <fieldset>
              <legend>{rulesEnabled ? "规则关系类型" : "表格抽取"}</legend>
              {(extraction === "open" || extraction === "hybrid") && (
                <small>开放抽取可保留规则范围以外的正文谓词。</small>
              )}
              <div className="choices">
                {system.data?.relations
                  .filter((r) => rulesEnabled || r === "表格属性")
                  .map((r) => (
                    <label key={r}>
                      <input
                        type="checkbox"
                        checked={ruleList.includes(r)}
                        onChange={(e) =>
                          setRelations(
                            e.target.checked
                              ? [...ruleList, r]
                              : ruleList.filter((x) => x !== r),
                          )
                        }
                      />
                      {r}
                    </label>
                  ))}
              </div>
            </fieldset>
          ) : (
            <>
              <label>
                发现管道
                <select value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="local">spaCy · textacy · PyATE</option>
                  <option value="assisted">
                    本地管道 + Qwen4 补录 + Decider 裁决
                  </option>
                </select>
              </label>
              <label>
                候选排序
                <select
                  value={algorithm}
                  onChange={(e) => setAlgorithm(e.target.value)}
                >
                  <option value="cvalues">C-Value</option>
                  <option value="combo_basic">ComboBasic</option>
                </select>
              </label>
            </>
          )}
          {(error || corpus.error || versions.error || system.error) && (
            <Feedback
              error={error || corpus.error || versions.error || system.error}
            />
          )}
          <div className="actions">
            <Button type="submit" disabled={busy}>
              <Plus />
              {busy ? "正在提交…" : graph ? "创建抽取任务" : "提交发现任务"}
            </Button>
            <Button type="button" variant="outline" onClick={back}>
              取消
            </Button>
          </div>
        </form>
        <Panel title="输入摘要" icon={<FileText size={17} />}>
          <dl>
            <dt>所属词库</dt>
            <dd>{library.name}</dd>
            <dt>参考版本</dt>
            <dd>
              <code>{version === "latest" ? library.version : version}</code>
            </dd>
          </dl>
          <h4>输入文档 · {selectedNames.length} 份</h4>
          {selectedNames.length ? (
            selectedNames.map((n, i) => <p key={i}>{n}</p>)
          ) : (
            <p className="muted">尚未选择文档</p>
          )}
        </Panel>
      </div>
    </>
  );
}

function Results({ task, revision }: { task: Detail; revision: number }) {
  const pages = usePages(),
    [selection, select] = useState("");
  const { data, error } = useData<Candidates>(
    "/libraries/" +
      task.library +
      "/candidates?" +
      params({ task: task.id, page: pages.page, page_size: pages.size }),
    revision + task.completed,
  );
  const candidate = data?.items.find((c) => c.id === selection);
  if (!data) return <Feedback error={error} />;
  return (
    <>
      <div className="heading">
        <h2>候选写法</h2>
        <small>
          {data.total} 条结果 · {data.pending} 条待审
        </small>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>候选写法</th>
              <th>原文位置</th>
              <th>审校状态</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((c) => (
              <tr key={c.id} data-selected={c.id === selection}>
                <td>
                  <button
                    className="table-title"
                    onClick={() => select(c.id === selection ? "" : c.id)}
                  >
                    {c.term}
                  </button>
                </td>
                <td>
                  <code>{c.code}</code>
                  <small>{c.location}</small>
                </td>
                <td>
                  <Status value={c.status} />
                  {c.correction && (
                    <small className="correction-label">有更正草稿</small>
                  )}
                  {c.target && <small>{c.target.name}</small>}
                  <button
                    className="text-link"
                    onClick={() => go("review", task.id, c.id)}
                  >
                    查看审校
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!data.total && <Feedback text="本任务没有发现新的候选写法。" />}
      <Pager data={data} pages={pages} label="任务候选列表分页" />
      {candidate && <CandidateEvidence key={candidate.id} c={candidate} />}
    </>
  );
}

export function CandidateEvidence({ c }: { c: Candidate }) {
  const distribution = c.advice.probabilities;
  const probability =
    c.advice.decision && distribution
      ? Array.isArray(distribution)
        ? distribution.find((p) => p.value === c.advice.decision)?.probability
        : distribution[c.advice.decision]
      : undefined;
  return (
    <div className="candidate-evidence">
      <h4>原文证据</h4>
      <Quote text={c.text} start={c.start} end={c.end} />
      <small>
        <a
          href={
            "/api/libraries/" +
            c.library +
            "/documents/" +
            c.document +
            "/source"
          }
          download
        >
          {c.source}
        </a>{" "}
        · {c.code} · 字符 [{c.start}, {c.end})
      </small>
      <h4>发现依据</h4>
      <p>
        {c.method}
        {c.advice.algorithm && " · " + c.advice.algorithm}
      </p>
      {c.advice.standards?.map((s, i) => (
        <p key={i} title={s.edition}>
          {s.source} · <code>{s.code}</code> {s.preferred}
        </p>
      ))}
      {c.advice.decision && (
        <p>
          Decider　
          {
            (
              {
                accept: "建议收录",
                reject: "建议排除",
                review: "建议待核",
              } as Record<string, string>
            )[c.advice.decision]
          }
          {typeof probability === "number" &&
            " · " + (probability * 100).toFixed(1) + "%"}
        </p>
      )}
      {c.advice.basis && <p>{c.advice.basis}</p>}
      {c.ai_review && (
        <>
          <h4>AI 审校记录</h4>
          <AiReviewResult term={c.term} result={c.ai_review} />
        </>
      )}
    </div>
  );
}

export function TaskDetail({
  id,
  graph,
  revision,
  notify,
  scope,
}: {
  id: string;
  graph: boolean;
  revision: number;
  notify: Notify;
  scope: (lib: string) => void;
}) {
  const [tick, bump] = useState(0),
    [busy, setBusy] = useState(false);
  const { data: t, error } = useData<Detail>(
    "/tasks/" + encodeURIComponent(id),
    revision + tick,
    true,
  );
  const owner = t?.library;
  useEffect(() => {
    if (owner) scope(owner);
  }, [owner, scope]);
  const back = () => go(graph ? "graph" : "tasks");
  const backLink = (
    <button className="back" onClick={back}>
      <ArrowLeft size={15} />
      返回{graph ? "抽取" : "发现"}任务
    </button>
  );
  if (!t)
    return (
      <>
        {backLink}
        <Feedback error={error} />
      </>
    );
  const actualGraph = t.kind === "graph";
  const rules =
    actualGraph && typeof t.config.rules_version === "string"
      ? t.config.rules_version
      : "";
  const extraction =
    t.config.extraction_mode === "ontology"
      ? "本体引导"
      : t.config.extraction_mode === "open"
        ? "开放抽取"
        : t.config.extraction_mode === "hybrid"
          ? "混合抽取"
          : t.config.extraction_mode === "rules"
            ? "规则抽取"
            : "";
  async function retry() {
    setBusy(true);
    try {
      await post("/tasks/" + id + "/retry");
      bump((n) => n + 1);
      notify("已排队续跑失败文档");
    } catch (e) {
      notify(message(e));
    } finally {
      setBusy(false);
    }
  }
  const taskInfo = (
    <Panel title="任务信息" icon={<ClipboardList size={17} />}>
      <dl>
        <dt>任务编号</dt>
        <dd>
          <code>{t.id}</code>
        </dd>
        <dt>固定词库版本</dt>
        <dd>
          <code>{t.version}</code>
        </dd>
        {Array.isArray(t.config.lexicons) && (
          <>
            <dt>固定专业词表</dt>
            <dd>
              {t.config.lexicons.length
                ? t.config.lexicons.map((i) => (
                    <p key={i.id} title={i.edition}>
                      {i.name} · v{i.number}
                      {i.suppress ? " · 排除" : ""}
                    </p>
                  ))
                : "仅已发布概念"}
            </dd>
          </>
        )}
        <dt>文档进度</dt>
        <dd>
          {t.completed} / {t.file_count}
        </dd>
        <dt>管道</dt>
        <dd>
          {actualGraph
            ? ("spaCy · 关系规则 " + rules).trim()
            : t.mode === "assisted"
              ? "本地管道 + Qwen4 + Decider"
              : t.mode === "imported"
                ? "历史原文记录"
                : "spaCy · textacy · PyATE"}
        </dd>
        {extraction && (
          <>
            <dt>抽取方式</dt>
            <dd>
              {extraction}
              {["open", "hybrid"].includes(String(t.config.extraction_mode)) &&
                " · Open IE v" + String(t.config.open_ie_version)}
            </dd>
            <dt>实体链接</dt>
            <dd>{t.config.use_lexicon ? "使用固定词库" : "关闭"}</dd>
            {"use_bindings" in t.config && (
              <>
                <dt>概念映射</dt>
                <dd>
                  {t.config.use_bindings
                    ? "版本 " +
                      String(t.config.binding_version) +
                      " · " +
                      String(t.config.binding_count) +
                      " 条"
                    : "关闭"}
                </dd>
                <dt>类层级</dt>
                <dd>修订 {String(t.config.class_revision)}</dd>
              </>
            )}
            <dt>本体谓词</dt>
            <dd>
              {!t.config.map_predicates
                ? "关闭"
                : t.config.predicate_count === 0
                  ? "暂无可用谓词"
                  : t.config.ontology_version
                    ? "版本 " + String(t.config.ontology_version)
                    : "暂无已发布谓词"}
            </dd>
          </>
        )}
        {rules === "v1" && (
          <>
            <dt>历史结果</dt>
            <dd>
              旧规则可能将表格中的序号、表头和勾选符号组成关系。对同一文档新建抽取任务即可使用新版规则。
            </dd>
          </>
        )}
        {t.reused_from && (
          <>
            <dt>复用任务</dt>
            <dd>
              <button
                className="text-link"
                onClick={() =>
                  go(actualGraph ? "graph-task" : "task", t.reused_from!)
                }
              >
                {t.reused_from}
              </button>
            </dd>
          </>
        )}
        {t.mode === "assisted" && (
          <>
            <dt>补录模型</dt>
            <dd>{String(t.config.qwen_model)}</dd>
            <dt>裁决模型</dt>
            <dd>{String(t.config.decider_model)}</dd>
          </>
        )}
        {t.finished && (
          <>
            <dt>结束时间</dt>
            <dd>{stamp(t.finished)}</dd>
          </>
        )}
      </dl>
      <h4>输入文档 · {t.file_count} 份</h4>
      {t.documents.map((d) => (
        <div key={d.id} className="file-row">
          <a
            href={
              "/api/libraries/" + t.library + "/documents/" + d.id + "/source"
            }
            download
          >
            {d.name}
          </a>
          <Status value={d.status || "queued"} />
          {d.corpus_version && (
            <button
              className="text-link"
              onClick={() => go("corpus", d.domain || "", d.corpus_version!)}
            >
              查看语料 v{d.number}
            </button>
          )}
          <small>SHA-256　{d.digest.slice(0, 16)}…</small>
          {d.error && <small className="error">{d.error}</small>}
        </div>
      ))}
    </Panel>
  );
  const visual = actualGraph && !!t.completed;
  return (
    <>
      {visual ? (
        <div className="graph-heading">
          <div className="graph-heading-copy">
            <div>
              {backLink}
              <span>{t.id}</span>
              <span>词库 {t.version}</span>
              {rules && (
                <span className={rules === "v1" ? "graph-legacy" : undefined}>
                  {extraction ||
                    (rules === "v1" ? "历史规则" : "抽取规则") + " " + rules}
                </span>
              )}
            </div>
            <div className="title-row">
              <h1 title={t.name}>{t.name}</h1>
              <Status value={t.status} />
            </div>
          </div>
          <div className="actions">
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                go(
                  "graph-review",
                  String(t.config.domain || t.documents[0]?.domain || ""),
                  t.id,
                )
              }
            >
              <ListChecks />
              事实审核
            </Button>
            <Dialog>
              <DialogTrigger asChild>
                <Button variant="outline" size="sm">
                  <ClipboardList />
                  任务信息
                </Button>
              </DialogTrigger>
              <DialogContent
                className="graph-info"
                aria-describedby={undefined}
              >
                <DialogTitle className="sr-only">任务信息</DialogTitle>
                {taskInfo}
              </DialogContent>
            </Dialog>
            <Button variant="outline" size="sm" asChild>
              <a
                href={
                  "/api/tasks/" +
                  encodeURIComponent(id) +
                  "/graph?download=true"
                }
                download
              >
                <Download />
                导出 JSON
              </a>
            </Button>
            {t.status === "failed" && (
              <Button size="sm" disabled={busy} onClick={retry}>
                续跑失败文档
              </Button>
            )}
          </div>
        </div>
      ) : (
        <>
          {backLink}
          <div className="hero">
            <div>
              <div className="title-row">
                <h1>{t.name}</h1>
                <Status value={t.status} />
              </div>
              <p>
                <code>{t.id}</code>　·　提交于 {stamp(t.created)}
              </p>
            </div>
            {t.candidate_count > 0 && (
              <Button
                onClick={() => {
                  scope(t.library);
                  go("review", t.id);
                }}
              >
                <ListChecks />
                审校本任务候选
              </Button>
            )}
            {t.status === "failed" && (
              <Button variant="outline" disabled={busy} onClick={retry}>
                续跑失败文档
              </Button>
            )}
          </div>
        </>
      )}
      <div className={visual ? "graph-body" : "split"}>
        <section
          className={visual ? "graph-results" : "list-pane"}
          aria-label={actualGraph ? "图谱与证据" : "候选写法"}
        >
          {t.error && <Feedback error={t.error} />}
          {t.completed ? (
            actualGraph ? (
              <GraphResults
                key={id}
                id={id}
                revision={revision + t.completed}
              />
            ) : (
              <Results task={t} revision={revision} />
            )
          ) : (
            !t.error && (
              <Feedback
                text={
                  t.status === "running"
                    ? "正在处理输入文档…"
                    : "等待开始处理文档…"
                }
              />
            )
          )}
        </section>
        {!visual && taskInfo}
      </div>
    </>
  );
}
