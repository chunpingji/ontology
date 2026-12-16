"use client";
import { useState } from "react";
import { Archive, Download, Play, RefreshCw, Save } from "lucide-react";
import { go, message, post, stamp, useData, type Named } from "@/lib/api";
import { actor, pretty } from "@/lib/facts";
import {
  kinds,
  states,
  links,
  type Change,
  type ResourceVersions,
  type GovernanceProps,
} from "@/lib/modeling";
import { Button } from "./ui/button";
import { Feedback } from "./shared";
import { Expert, experts } from "./modeling";
import { CompareMap } from "./ontology-map";
import {
  readCarry,
  linkedSets,
  type Plan,
  type SetInfo,
  type SetIndex as Info,
  type SourceModel,
} from "@/lib/ontology-map";

type Props = GovernanceProps & { model: SourceModel; onRefresh: () => void };
type Counts = Record<string, number>;
type Mapping = {
  status: string;
  name?: string;
  reason?: string;
  details?: string[];
};
type Effect = { rows: number; positions: number; mapped: number };
type Result = {
  id: string;
  evidence: string;
  triple: string[];
  method: string;
  polarity: string;
  modality: string;
  change: string;
  original: Mapping;
  before: Mapping;
  after: Mapping;
  causes: (Named & { without: Mapping })[];
};
type Report = {
  versions: ResourceVersions;
  plan: Plan;
  graph: string;
  token: string;
  errors: string[];
  warnings: string[];
  pending: number;
  library: string;
  library_version: string;
  task_version?: number;
  task_classes?: number;
  pipeline?: string;
  changes: (Change & { requires: string[]; types: Named[] })[];
  sources: { id: string; support: number; target: string; stale: boolean }[];
  impact?: {
    total: number;
    skipped: number;
    rows: Result[];
    effects: Record<string, Effect>;
    original: Counts;
    before: Counts;
    after: Counts;
    delta: Counts;
  };
};
type Saved = SetInfo & {
  report: Report;
  stale: boolean;
  current_errors: string[];
  history: {
    revision: number;
    actor: string;
    created: string;
    note: string;
    action: string;
  }[];
};
const changes: Record<string, string> = {
  added: "新增映射",
  lost: "丢失映射",
  switched: "切换谓词",
  review: "转为待核",
  cleared: "退出待核",
  same: "未变化",
};
const mapping = (m: Mapping) => m.name || pretty(m.status);
const explain = (m: Mapping) => m.details?.join("，") || m.reason;
const changeKind = (kind: string) =>
  kind === "predicate" ? "关系谓词" : kinds[kind];
const methods: Record<string, string> = {
  open_ie: "开放抽取",
  text: "全部正文",
  all: "全部断言",
  rule: "规则抽取",
  table: "表格抽取",
  ontology: "本体引导",
};

function Results({
  report: r,
  domain,
  model,
}: {
  report: Report;
  domain: string;
  model?: SourceModel;
}) {
  const [filter, setFilter] = useState("changed"),
    [view, tab] = useState("diff");
  const a = r.impact;
  const byId = (key: string) =>
    r.changes.find((c) => c.id === key)?.name || key;
  const rows =
    a?.rows.filter(
      (row) =>
        filter === "all" ||
        (filter === "changed" ? row.change !== "same" : row.change === filter),
    ) || [];
  return (
    <>
      <div className="model-line">
        <h2>
          {r.plan.task} · {methods[r.plan.method]}
        </h2>
        <span className="fact-tag">模拟配置</span>
        {a && model && (
          <CompareMap
            domain={domain}
            model={model}
            plan={r.plan}
            versions={r.versions}
          />
        )}
        <a
          download={r.plan.task + "-impact.json"}
          href={
            "data:application/json;charset=utf-8," +
            encodeURIComponent(JSON.stringify(r, null, 2))
          }
        >
          <Download size={14} />
          导出报告
        </a>
      </div>
      <p className="muted">
        {r.library} {r.library_version} · 抽取版本 {r.pipeline ?? "未知"} · 本体{" "}
        {r.task_version ?? "未启用"} → {r.versions.version} · 类修订{" "}
        {r.task_classes ?? "未知"} → {r.versions.classes} · 图谱{" "}
        {r.graph.slice(0, 12)}…
      </p>
      <p className="model-info">
        共 {r.changes.length} 项变更，{r.pending}{" "}
        项待审核。固定原始断言，按当前生效类、已发布谓词与概念映射重新计算基线。试算不会发布配置或重新抽取。
      </p>
      {r.errors.map((x, i) => (
        <p className="error" key={i}>
          {x}
        </p>
      ))}
      {r.warnings.length > 0 && (
        <details>
          <summary className="model-warning">
            {r.warnings.length} 项需核对
          </summary>
          {r.warnings.map((x, i) => (
            <p key={i}>{x}</p>
          ))}
        </details>
      )}
      {r.sources.length > 0 && (
        <div className="model-line">
          关联建模建议{" "}
          {r.sources.map((s) => (
            <button
              key={s.id}
              className="text-link"
              onClick={() => go("ontology", domain, "suggestions", "", s.id)}
            >
              {byId(s.target)} · 支持 {s.support} {s.stale ? "· 已变化" : ""} ↗
            </button>
          ))}
        </div>
      )}
      {a && (
        <>
          <div className="model-table">
            <table>
              <thead>
                <tr>
                  <th>
                    可回放 {a.rows.length} / {a.total} 条
                  </th>
                  <th>已映射</th>
                  <th>待核</th>
                  <th>未映射</th>
                  <th>已映射位置</th>
                </tr>
              </thead>
              <tbody>
                {(["original", "before", "after"] as const).map((k, i) => (
                  <tr key={k}>
                    <td>{["任务原记录", "当前已发布", "叠加所选变更"][i]}</td>
                    {[
                      "mapped",
                      "needs_review",
                      "unmapped",
                      "mapped_positions",
                    ].map((col) => (
                      <td key={col}>{a[k][col] || 0}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {a.skipped > 0 && (
            <small>
              跳过 {a.skipped} 条结构标签或缺原始谓词的记录，未计入上表。
            </small>
          )}
          {!a.rows.length && (
            <p className="model-warning">
              {a.total
                ? "所选记录均无可回放的原始谓词，无法判断映射影响。请选用保留原始谓词的图谱任务。"
                : "这个任务在所选范围没有断言。请调整范围或切换任务。"}
            </p>
          )}
          <div className="model-line">
            {Object.entries(changes).map(([k, title]) => (
              <span key={k}>
                {title} <b>{a.delta[k] || 0}</b>
              </span>
            ))}
          </div>
          <div className="model-line">
            <Button
              size="sm"
              variant={view === "diff" ? "default" : "outline"}
              onClick={() => tab("diff")}
            >
              逐条差异
            </Button>
            <Button
              size="sm"
              variant={view === "effect" ? "default" : "outline"}
              onClick={() => tab("effect")}
            >
              逐项移除试算
            </Button>
            {view === "diff" && (
              <select
                aria-label="变化类型"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              >
                <option value="changed">仅变化</option>
                <option value="all">全部</option>
                {Object.entries(changes).map(([id, v]) => (
                  <option value={id} key={id}>
                    {v}
                  </option>
                ))}
              </select>
            )}
          </div>
          {view === "diff" ? (
            <div className="model-evidence">
              {!rows.length && <p>此范围没有匹配的映射变化。</p>}
              {rows.map((row) => (
                <details key={row.id}>
                  <summary>
                    <span
                      className="fact-tag"
                      data-state={
                        row.change === "added"
                          ? "support"
                          : row.change === "same"
                            ? ""
                            : "dispute"
                      }
                    >
                      {changes[row.change]}
                    </span>
                    　{row.triple.join(" → ")}　
                    <small>
                      {mapping(row.before)} → {mapping(row.after)}
                    </small>
                  </summary>
                  <p>
                    {pretty(row.method)} · {row.polarity} · {row.modality}
                    　任务原记录 {mapping(row.original)}
                  </p>
                  {explain(row.before) && (
                    <p>当前配置　{explain(row.before)}</p>
                  )}
                  {explain(row.after) && <p>模拟配置　{explain(row.after)}</p>}
                  {row.causes.map((c) => (
                    <p key={c.id}>
                      移除「{c.name}」后　{mapping(c.without)}　
                      {explain(c.without)}
                    </p>
                  ))}
                  <button
                    className="text-link"
                    onClick={() =>
                      go("graph-review", domain, r.plan.task, row.id)
                    }
                  >
                    查看原始断言 {row.evidence.split("/").pop()} ↗
                  </button>
                </details>
              ))}
            </div>
          ) : (
            <>
              <p>
                每次从完整方案中移除一项，统计结果变化。同一条断言可依赖多个变更，不能把各行相加。
              </p>
              <div className="model-table">
                <table>
                  <thead>
                    <tr>
                      <th>变更与依赖</th>
                      <th>影响行</th>
                      <th>其中已映射</th>
                      <th>位置</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...r.changes]
                      .sort(
                        (x, y) =>
                          a.effects[y.id].mapped - a.effects[x.id].mapped,
                      )
                      .map((c) => (
                        <tr key={c.id}>
                          <td>
                            <button
                              className="text-link"
                              onClick={() =>
                                go("ontology", domain, "review", "", c.id)
                              }
                            >
                              {c.name}
                            </button>
                            <small>
                              {changeKind(c.kind)} ·{" "}
                              {c.types.map((t) => t.name).join(" / ") ||
                                "无类型约束"}
                              {c.requires.length > 0 &&
                                " · 依赖 " + c.requires.map(byId).join("、")}
                            </small>
                          </td>
                          <td>{a.effects[c.id].rows}</td>
                          <td>{a.effects[c.id].mapped}</td>
                          <td>{a.effects[c.id].positions}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}

function Editor({
  info,
  saved,
  props,
  refresh,
  expert,
}: {
  info: Info;
  saved?: Saved;
  props: Props;
  refresh: (key: string) => void;
  expert: string;
}) {
  const { domain, notify, catalog } = props,
    root = "/domains/" + encodeURIComponent(domain) + "/change-sets";
  const seed = saved ? undefined : readCarry(props.initial, info);
  const [plan, update] = useState<Plan>(
    saved?.plan ||
      seed?.plan || {
        task: info.tasks[0]?.id || "",
        method: "open_ie",
        items: [],
        dependencies: [],
      },
  );
  const [name, title] = useState(saved?.name || ""),
    [note, reason] = useState(""),
    [busy, wait] = useState(false),
    [error, fail] = useState("");
  const [result, setResult] = useState<Report | undefined>(saved?.report),
    [a, first] = useState(""),
    [b, second] = useState(""),
    [mode, change] = useState("");
  const [previous, show] = useState(""),
    [rerun, mark] = useState(false);
  const prior = useData<Saved>(
    saved && previous ? root + "/" + saved.id + "?revision=" + previous : null,
  );
  const frozen = saved?.status === "archived";
  const selected = info.items.filter((i) => plan.items.includes(i.id));
  const visible = info.items
    .filter((i) => !mode || i.kind === mode)
    .sort(
      (a, b) =>
        Number(seed?.plan.items.includes(b.id) ?? false) -
        Number(seed?.plan.items.includes(a.id) ?? false),
    );
  const related = seed ? linkedSets(info, seed.plan.items) : [];
  const all =
    visible.length > 0 && visible.every((i) => plan.items.includes(i.id));
  const label = (id: string) =>
    info.items.find((x) => x.id === id)?.name ||
    saved?.report.changes.find((x) => x.id === id)?.name ||
    id;
  function modify(p: Partial<Plan>) {
    update({ ...plan, ...p });
    setResult(undefined);
    fail("");
    show("");
    mark(false);
  }
  function choices(ids: string[]) {
    modify({
      items: ids,
      dependencies: plan.dependencies.filter(([item]) => ids.includes(item)),
    });
  }
  async function act(action: string) {
    wait(true);
    fail("");
    show("");
    try {
      if (action === "preview") {
        setResult(undefined);
        const report = await post<Report>(root + "/preview", plan);
        setResult(report);
        mark(true);
      } else {
        const revision = saved?.revision || 0;
        const res =
          action === "archive"
            ? await post<{ id: string }>(root + "/" + saved?.id + "/archive", {
                expert,
                revision,
                note,
              })
            : await post<{ id: string }>(root, {
                id: saved?.id || "",
                name,
                plan,
                expert,
                revision,
                note,
                token: result?.token,
              });
        notify(action === "archive" ? "已归档" : "已保存变更集与预览快照");
        refresh(res.id);
      }
    } catch (e) {
      fail(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <div className="model-grid set-grid">
      <aside>
        <fieldset disabled={busy || frozen} className="model-fields">
          <label>
            变更集名称
            <input
              value={name}
              maxLength={120}
              onChange={(e) => title(e.target.value)}
              placeholder="保存时填写"
            />
          </label>
          <div className="model-pair">
            <label>
              基准任务
              <select
                aria-label="基准任务"
                value={plan.task}
                onChange={(e) => modify({ task: e.target.value })}
              >
                {info.tasks.map((t) => (
                  <option key={t.id} title={t.name}>
                    {t.id}
                  </option>
                ))}
              </select>
            </label>
            <label>
              断言范围
              <select
                aria-label="断言范围"
                value={plan.method}
                onChange={(e) => modify({ method: e.target.value })}
              >
                {Object.entries(methods).map(([k, v]) => (
                  <option value={k} key={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="model-line">
            <strong>已选 {plan.items.length} 项</strong>
            <select
              value={mode}
              aria-label="变更类型"
              onChange={(e) => change(e.target.value)}
            >
              <option value="">全部类型</option>
              {["predicate", "binding", "expression"].map((k) => (
                <option key={k} value={k}>
                  {changeKind(k)}
                </option>
              ))}
            </select>
            <button
              className="text-link"
              onClick={() =>
                choices(
                  all
                    ? plan.items.filter((k) => !visible.some((c) => c.id === k))
                    : Array.from(
                        new Set([...plan.items, ...visible.map((c) => c.id)]),
                      ),
                )
              }
            >
              {all ? "取消全选" : "全选当前范围"}
            </button>
          </div>
          {plan.items.length > 300 && (
            <p className="model-warning" role="alert">
              一次最多预览 300 个变更。请移除至少 {plan.items.length - 300} 项。
            </p>
          )}
          <div className="model-options">
            {visible.map((c) => (
              <label key={c.id} data-picked={plan.items.includes(c.id)}>
                <input
                  type="checkbox"
                  checked={plan.items.includes(c.id)}
                  onChange={(e) =>
                    choices(
                      e.target.checked
                        ? [...plan.items, c.id]
                        : plan.items.filter((x) => x !== c.id),
                    )
                  }
                />
                <span>
                  {c.name}
                  <small>
                    {c.kind === "binding"
                      ? links[c.proposal.link || ""] +
                        " · " +
                        c.proposal.library
                      : c.kind === "expression"
                        ? "原文反馈 · " + c.proposal.raw
                        : "关系谓词"}
                  </small>
                </span>
                <small>{states[c.status]}</small>
              </label>
            ))}
            {plan.items
              .filter((id) => !info.items.some((c) => c.id === id))
              .map((id) => (
                <button
                  key={id}
                  className="text-link"
                  onClick={() => choices(plan.items.filter((i) => i !== id))}
                >
                  {label(id)} 已离开队列 · 移除
                </button>
              ))}
            {!visible.length && <p className="muted">此范围没有待处理变更。</p>}
          </div>
          <details>
            <summary>前置依赖 · {plan.dependencies.length}</summary>
            <div className="model-pair">
              <select
                aria-label="依赖方"
                value={a}
                onChange={(e) => first(e.target.value)}
              >
                <option value="">变更项</option>
                {selected.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="前置项"
                value={b}
                onChange={(e) => second(e.target.value)}
              >
                <option value="">依赖的前置项</option>
                {info.items
                  .filter((c) => c.id !== a)
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
              </select>
            </div>
            <button
              className="text-link"
              disabled={
                !plan.items.includes(a) ||
                !b ||
                a === b ||
                plan.dependencies.some(([x, y]) => x === a && y === b)
              }
              onClick={() =>
                modify({ dependencies: [...plan.dependencies, [a, b]] })
              }
            >
              添加依赖
            </button>
            {plan.dependencies.map(([x, y], i) => (
              <p key={i}>
                {label(x)} 依赖 {label(y)}　
                <button
                  className="text-link"
                  onClick={() =>
                    modify({
                      dependencies: plan.dependencies.filter((_, j) => j !== i),
                    })
                  }
                >
                  移除
                </button>
              </p>
            ))}
          </details>
          <label>
            说明
            <input
              value={note}
              maxLength={1000}
              onChange={(e) => reason(e.target.value)}
              placeholder="归档时必填"
            />
          </label>
          <div className="model-line">
            <Button
              size="sm"
              onClick={() => act("preview")}
              disabled={
                !plan.items.length || plan.items.length > 300 || !plan.task
              }
            >
              <Play />
              {busy ? "处理中…" : "检查并预览"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => act("save")}
              disabled={!result?.impact || !rerun || !name.trim() || !expert}
            >
              <Save />
              保存变更集
            </Button>
            {saved && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => act("archive")}
                disabled={!expert || !note.trim()}
              >
                <Archive />
                归档
              </Button>
            )}
          </div>
        </fieldset>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </aside>
      <section>
        {saved && (
          <div className="model-line">
            <strong>
              {states[saved.status]} · 修订 {saved.revision}
            </strong>
            <select
              value={previous}
              aria-label="变更集历史"
              onChange={(e) => show(e.target.value)}
            >
              <option value="">当前方案</option>
              {saved.history.map((h) => (
                <option key={h.revision} value={h.revision}>
                  #{h.revision} · {actor(catalog, h.actor)} · {stamp(h.created)}{" "}
                  · {h.note || "已保存"}
                </option>
              ))}
            </select>
          </div>
        )}
        {saved?.stale && !rerun && (
          <p className="model-warning">
            已保存的依据已变化，请重新检查。{saved.current_errors.join("；")}
          </p>
        )}
        {previous ? (
          prior.data ? (
            <>
              <p className="model-info">
                历史快照 · {prior.data.name} · 修订 {previous}　
                {prior.data.note}
              </p>
              <Results
                key={previous}
                report={prior.data.report}
                domain={domain}
              />
            </>
          ) : (
            <Feedback error={prior.error} />
          )
        ) : result ? (
          <Results
            key={result.token}
            report={result}
            domain={domain}
            model={saved?.stale && !rerun ? undefined : props.model}
          />
        ) : (
          <div className="model-empty">
            <Play />
            <h2>
              {seed
                ? "已带入 " + seed.plan.items.length + " 项变更"
                : "固定断言影响预览"}
            </h2>
            {seed && (
              <>
                {seed.suggestion && (
                  <button
                    className="text-link"
                    onClick={() =>
                      go("ontology", domain, "suggestions", "", seed.suggestion)
                    }
                  >
                    返回来源建议 ↗
                  </button>
                )}
                {!seed.suggestion && seed.focus && (
                  <button
                    className="text-link"
                    onClick={() =>
                      go("ontology", domain, "map", "", seed.focus)
                    }
                  >
                    在图上查看来源 ↗
                  </button>
                )}
                {!!seed.skipped && (
                  <p className="model-warning">
                    {seed.skipped} 项已离开当前领域的可选队列，已跳过。
                  </p>
                )}
                {seed.missingTask && (
                  <p className="model-warning">
                    来源任务不可用，请重新核对基准任务。
                  </p>
                )}
                {related.map((s) => (
                  <button
                    key={s.id}
                    className="text-link"
                    onClick={() => go("ontology", domain, "sets", "", s.id)}
                  >
                    查看关联方案 · {s.name} ↗
                  </button>
                ))}
              </>
            )}
            {!!selected.length && (
              <div className="atlas-selected">
                {selected.map((c) => (
                  <button
                    key={c.id}
                    disabled={busy || frozen}
                    aria-label={"移除 " + c.name}
                    onClick={() =>
                      choices(plan.items.filter((id) => id !== c.id))
                    }
                  >
                    {c.name} ×
                  </button>
                ))}
              </div>
            )}
            <p>
              {!info.tasks.length
                ? "请先完成图谱抽取，获得可回放的原始断言。"
                : !info.items.length
                  ? "当前没有待审核或待发布的变更。可从关系聚合选取证据，发起建模建议。"
                  : selected.length
                    ? "核对基准任务和所选变更，点击“检查并预览”查看映射变化，再用“图上对照”查看结构差异。"
                    : "选择任务与变更，检查依赖、类型及版本冲突。可查看每条映射变化及逐项移除后的影响。"}
            </p>
            {!info.tasks.length ? (
              <Button variant="outline" onClick={() => go("graph")}>
                图谱抽取
              </Button>
            ) : (
              !info.items.length && (
                <Button
                  variant="outline"
                  onClick={() => go("graph-groups", domain, plan.task)}
                >
                  从关系聚合开始
                </Button>
              )
            )}
            <small>{plan.items.length} 项已选 · 仅模拟，不发布</small>
          </div>
        )}
      </section>
    </div>
  );
}

export function ChangeSets(props: Props) {
  const { domain, catalog, initial } = props;
  const [revision, bump] = useState(0),
    [id, select] = useState(initial.startsWith("pick?") ? "" : initial),
    [seed, setSeed] = useState(initial),
    [expert, setExpert] = useState(experts(catalog)[0]?.id || "");
  const root = "/domains/" + encodeURIComponent(domain) + "/change-sets";
  const { data, error } = useData<Info>(root, revision);
  const detail = useData<Saved>(id ? root + "/" + id : null, revision);
  function refresh(key: string) {
    props.onRefresh();
    select(key);
    if (key) setSeed("");
    bump((r) => r + 1);
  }
  if (!data) return <Feedback error={error} />;
  return (
    <section className="model-work">
      <div className="model-line">
        <select
          aria-label="选择变更集"
          value={id}
          onChange={(e) => {
            setSeed("");
            select(e.target.value);
          }}
        >
          <option value="">新建变更集</option>
          {data.sets.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} · {states[s.status]} · r{s.revision}
            </option>
          ))}
        </select>
        <small>
          当前版本 {data.versions.version} · 类修订 {data.versions.classes} ·{" "}
          {data.items.length} 项可选
        </small>
        <span style={{ flex: 1 }} />
        <Expert catalog={catalog} value={expert} onChange={setExpert} />
        <Button variant="outline" size="sm" onClick={() => refresh(id)}>
          <RefreshCw />
          刷新
        </Button>
      </div>
      {id && !detail.data ? (
        <Feedback error={detail.error} />
      ) : (
        <Editor
          key={id + ":" + revision + ":" + detail.data?.revision}
          props={{ ...props, initial: seed }}
          saved={detail.data}
          info={data}
          expert={expert}
          refresh={refresh}
        />
      )}
    </section>
  );
}
