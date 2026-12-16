"use client";

import { useEffect, useRef, useState } from "react";
import {
  Layers,
  Plus,
  Sparkles,
  Tags,
  History,
  ExternalLink,
  Trash2,
} from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { Feedback, Panel, Pager, Quote, SearchBox, usePages } from "./shared";
import { CorpusPicker, type CorpusVersion } from "./corpus";
import type { Suggestion } from "@/lib/modeling";
import { RelatedSuggestions } from "./modeling";
import {
  BatchReviewActions,
  BatchReviewDialog,
  reviewActions,
  type ReviewBatch,
} from "./type-batch-review";
import {
  corpusLink,
  go,
  message,
  params,
  post,
  stamp,
  useData,
  type SemanticType,
  type Notify,
  type Catalog,
  type Evidence,
  type Named,
  type Paged,
} from "@/lib/api";

export const statusName: Record<string, string> = {
  active: "已生效",
  pending: "待审核",
  hold: "保留待核",
  rejected: "已驳回",
  disabled: "已停用",
  merged: "已合并",
  deleted: "已删除",
  unknown: "未确定",
};
const actionName: Record<string, string> = {
  approve: "审核通过",
  edit: "编辑",
  hold: "保留待核",
  resume: "重新提审",
  reject: "驳回",
  merge: "合并",
  disable: "停用",
  restore: "恢复",
  suggest: "提出建议",
  enrich: "补充证据",
  delete: "删除建议",
};
const operations: Record<string, string[]> = {
  pending: ["edit", ...reviewActions.pending],
  hold: ["edit", ...reviewActions.hold],
  active: ["edit", "merge", "disable"],
  disabled: ["restore"],
  rejected: ["resume"],
  merged: [],
};
export type Entry = SemanticType & {
  parent: string;
  target: string;
  reviewer?: string;
  updated: string;
  references: number;
  candidates: number;
  evidence: Evidence[];
  check_outcome?: Outcome;
  disputed?: string;
};
const outcomes = {
  new: "新增建议",
  reuse: "复用类型",
  hierarchy: "层级建议",
  review: "疑似重复",
};
type Outcome = keyof typeof outcomes;
const relations = {
  same: "同义",
  narrower: "建议是下位类",
  broader: "建议是上位类",
  different: "不同类型",
  uncertain: "无法确定",
};
const inclusion = {
  all: "全部包含",
  not_all: "未完全包含",
  unknown: "无法确定",
};
type TypeDescription = Pick<
  SemanticType,
  "name" | "definition" | "en" | "aliases" | "positive" | "negative"
>;
type CheckReport = Named & {
  proposal: TypeDescription;
  outcome: Outcome;
  status: string;
  evidence: Evidence;
  reason: string;
  exact: Record<string, string[]>;
  created?: string;
  comparisons: (Named & {
    relation: keyof typeof relations;
    coverage?: {
      forward: keyof typeof inclusion;
      reverse: keyof typeof inclusion;
    };
    compared: TypeDescription & { ancestors: string[]; evidence: Evidence[] };
    scores: { bm25?: number; cosine?: number };
  })[];
};
type Generation = {
  ids: string[];
  skipped: number;
  segments: number;
  decisions: CheckReport[];
};
type Index = { items: Entry[]; documents: CorpusVersion[] };
type Detail = {
  item: Entry;
  checks: CheckReport[];
  occurrences: (Evidence & { tasks: string[] })[];
  concepts: (Named & { library: string })[];
};
type Event = {
  seq: number;
  actor: string;
  created: string;
  note: string;
  action: string;
  snapshot: Entry;
};
type Mutate = (record: Entry, notice: string) => void;
const provisional = (s: string) => s === "pending" || s === "hold";
const split = (s: string) =>
  s
    .split(/[、，,\n]/)
    .map((x) => x.trim())
    .filter(Boolean);

function TypeBadge({ status }: { status: string }) {
  return (
    <span className={"type-badge type-" + status}>{statusName[status]}</span>
  );
}

function CheckBadge({ outcome }: { outcome: Outcome }) {
  return (
    <span className={"type-badge check-" + outcome}>{outcomes[outcome]}</span>
  );
}

function Boundaries({ data }: { data: TypeDescription }) {
  const forms = [data.en, ...data.aliases].filter(Boolean);
  return (
    <>
      <p>{data.definition || "暂无定义"}</p>
      {forms.length > 0 && (
        <p className="muted">其他写法　{forms.join("、")}</p>
      )}
      {!!data.positive.length && (
        <p className="muted">正例　{data.positive.join("、")}</p>
      )}
      {!!data.negative.length && (
        <p className="muted">反例　{data.negative.join("、")}</p>
      )}
    </>
  );
}

function CheckDetails({
  report: r,
  domain,
}: {
  report: CheckReport;
  domain: string;
}) {
  const labels = Object.values(r.exact).flat();
  const proof = r.evidence;
  const comparisons = [...r.comparisons].sort(
    (a, b) =>
      Number(a.relation === "different") - Number(b.relation === "different"),
  );
  return (
    <div className="check-detail">
      <strong>{r.reason}</strong>
      {!!labels.length && (
        <p className="muted">命中写法　{labels.join("、")}</p>
      )}
      <h4>原建议 · {r.proposal.name}</h4>
      <Boundaries data={r.proposal} />
      <figure className="proof">
        <Quote text={proof.text} />
        <figcaption>
          {proof.source} {proof.source_version} · {proof.unit}
          {proof.corpus_version && (
            <a href={corpusLink(domain, proof.corpus_version, proof.unit)}>
              查看语料
            </a>
          )}
        </figcaption>
      </figure>
      {!!comparisons.length && <h4>逐项判断 · {comparisons.length}</h4>}
      {comparisons.map(({ id, name, relation, compared, scores, coverage }) => (
        <details
          key={id}
          open={relation !== "different"}
          className="check-pair"
        >
          <summary>
            {name}　<span>{relations[relation]}</span>
          </summary>
          {coverage && (
            <div className="muted">
              <p>
                “{name}”对原建议的覆盖　{inclusion[coverage.forward]}
              </p>
              <p>
                原建议对“{name}”的覆盖　{inclusion[coverage.reverse]}
              </p>
            </div>
          )}
          {r.exact[id] && (
            <p className="muted">匹配写法　{r.exact[id].join("、")}</p>
          )}
          <Boundaries data={compared} />
          {!!compared.ancestors.length && (
            <p>上位类型　{compared.ancestors.join(" › ")}</p>
          )}
          {compared.evidence.map((e, i) => (
            <figure className="proof" key={i}>
              <Quote text={e.text} />
              <figcaption>
                {e.source} {e.source_version} · {e.unit}
                {e.corpus_version && (
                  <a href={corpusLink(domain, e.corpus_version, e.unit)}>
                    查看语料
                  </a>
                )}
              </figcaption>
            </figure>
          ))}
          <small>
            {id}
            {scores.bm25 != null && " · BM25 " + scores.bm25.toFixed(2)}
            {scores.cosine != null &&
              " · 余弦相似度 " + scores.cosine.toFixed(3)}
          </small>
        </details>
      ))}
    </div>
  );
}

function CheckHistory({ data, domain }: { data: Detail; domain: string }) {
  if (!data.checks?.length) return null;
  return (
    <div className="check-history">
      <h4>语义查重 · {data.checks.length}</h4>
      {data.checks.map((r, i) => (
        <details
          key={i}
          open={
            i === 0 &&
            (r.outcome === "review" || r.outcome === "hierarchy") &&
            provisional(data.item.status)
          }
        >
          <summary>
            <CheckBadge outcome={r.outcome} />　{r.proposal.name}　
            <small>{r.created && stamp(r.created)}</small>
          </summary>
          <CheckDetails report={r} domain={domain} />
        </details>
      ))}
    </div>
  );
}

function Summary({ record: r, items }: { record: Entry; items: Entry[] }) {
  const parent = items.find((i) => i.id === r.parent),
    target = items.find((i) => i.id === r.target);
  return (
    <>
      <div className="title-row">
        <h2 className="lemma">{r.name}</h2>
        <TypeBadge status={r.status} />
      </div>
      {r.en && <p className="muted">{r.en}</p>}
      <p className="type-definition">
        {r.definition || "尚无定义，审核时可补充。"}
      </p>
      <dl className="type-values">
        {target && (
          <>
            <dt>合并目标</dt>
            <dd>{target.name}</dd>
          </>
        )}
        <dt>其他写法</dt>
        <dd>{r.aliases.join("、") || "—"}</dd>
        <dt>上位类型</dt>
        <dd>{parent?.name || "—"}</dd>
        <dt>正例</dt>
        <dd>{r.positive.join("、") || "—"}</dd>
        <dt>反例</dt>
        <dd>{r.negative.join("、") || "—"}</dd>
        <dt>来源</dt>
        <dd>
          {r.origin} · 修订 {r.revision}
        </dd>
      </dl>
    </>
  );
}

function Proofs({ data, domain }: { data: Detail; domain: string }) {
  const evidence = [...data.item.evidence, ...data.occurrences];
  const pages = usePages(3),
    page = Math.max(
      1,
      Math.min(pages.page, Math.ceil(evidence.length / pages.size)),
    );
  return (
    <>
      <h4>原文证据 · {evidence.length}</h4>
      {evidence
        .slice((page - 1) * pages.size, page * pages.size)
        .map((e, i) => (
          <figure className="proof" key={i}>
            <Quote text={e.text} start={e.start} end={e.end} />
            <figcaption>
              {e.unit}{" "}
              {"tasks" in e && Array.isArray(e.tasks) && e.tasks.join(" / ")}
              {e.url ? (
                <a href={e.url} target="_blank" rel="noreferrer">
                  {e.source} {e.source_version}
                  <ExternalLink size={12} />
                </a>
              ) : (
                e.source
              )}
              {e.corpus_version && (
                <a href={corpusLink(domain, e.corpus_version, e.unit)}>
                  查看语料
                </a>
              )}
            </figcaption>
          </figure>
        ))}
      {evidence.length > 3 && (
        <Pager
          data={{ total: evidence.length, page, page_size: pages.size }}
          pages={pages}
          label="类型证据分页"
        />
      )}
      {data.concepts.length > 0 && (
        <details>
          <summary>引用概念 · {data.concepts.length}</summary>
          {data.concepts.map((c) => (
            <p className="change" key={c.library + c.id}>
              {c.name}　
              <small>
                {c.library} · {c.id}
              </small>
            </p>
          ))}
        </details>
      )}
    </>
  );
}

function ReviewEvidence({
  root,
  domain,
  record,
}: {
  root: string;
  domain: string;
  record: Entry;
}) {
  const { data, error } = useData<Detail>(root + "/" + record.id);
  if (!data) return <Feedback error={error} />;
  if (data.item.revision !== record.revision) {
    return <Feedback error="建议已有变动，请刷新列表后重新审核。" />;
  }
  return (
    <>
      <CheckHistory data={data} domain={domain} />
      <Proofs data={data} domain={domain} />
    </>
  );
}

function ExpertSelect({
  experts,
  expert,
}: {
  experts: Named[];
  expert?: string;
}) {
  return (
    <label>
      审核专家
      <select
        name="expert"
        required
        defaultValue={expert || experts[0]?.id || ""}
      >
        {!experts.length && (
          <option value="">请先在团队设置中添加领域专家</option>
        )}
        {experts.map((e) => (
          <option key={e.id} value={e.id}>
            {e.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function DeleteSuggestions({
  root,
  records,
  experts,
  close,
  done,
  reload,
}: {
  root: string;
  records: Entry[];
  experts: Named[];
  close: () => void;
  done: (ids: string[]) => void;
  reload: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const result = await post<{ deleted: string[] }>(root + "/batch-delete", {
        items: records.map(({ id, revision }) => ({ id, revision })),
        expert: form.get("expert"),
        note: form.get("note"),
      });
      done(result.deleted);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent
        className="concept-dialog"
        aria-describedby="deletion-impact"
      >
        <DialogTitle>删除 {records.length} 条语义类型建议？</DialogTitle>
        <form className="editor" onSubmit={submit}>
          <p id="deletion-impact" className="muted">
            删除后，这些建议将退出待审队列，不再供候选审校选用。原始分类、概念、证据和变更记录保留。
          </p>
          <ul className="deletion-list" aria-label="待删除建议">
            {records.map((r) => (
              <li key={r.id}>
                <strong>{r.name}</strong>
                <small>
                  {r.origin} · {r.candidates} 处候选 · {r.references} 个概念
                </small>
              </li>
            ))}
          </ul>
          <ExpertSelect experts={experts} />
          <label>
            变更说明
            <Input
              name="note"
              placeholder="可选，记录删除原因"
              maxLength={1000}
            />
          </label>
          {error && <Feedback error={error} />}
          <div className="actions">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={close}
            >
              取消
            </Button>
            {error && (
              <Button type="button" variant="outline" onClick={reload}>
                刷新列表
              </Button>
            )}
            <Button
              type="submit"
              variant="destructive"
              disabled={busy || !experts.length}
            >
              {busy ? "正在删除…" : "确认删除"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Form({
  record: r,
  source,
  action,
  experts,
  expert,
  items,
  root,
  done,
  close,
}: {
  record?: Entry;
  source?: string;
  action: string;
  experts: Named[];
  expert?: string;
  items: Entry[];
  root: string;
  done: Mutate;
  close: () => void;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const editing = ["suggest", "edit", "approve"].includes(action);
  const options = items.filter((i) => i.id !== r?.id && i.status === "active");
  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    const form = new FormData(e.currentTarget);
    const v = (name: string) => String(form.get(name) || "").trim();
    const fields = editing
      ? {
          name: v("name"),
          en: v("en"),
          parent: v("parent"),
          definition: v("definition"),
          aliases: split(v("aliases")),
          positive: split(v("positive")),
          negative: split(v("negative")),
        }
      : undefined;
    try {
      const saved = await post<Entry>(
        root + (r ? "/" + r.id + "/review" : ""),
        r
          ? {
              action,
              fields,
              revision: r.revision,
              note: v("note"),
              expert: v("expert"),
              target: v("target"),
            }
          : fields,
      );
      done(saved, r ? "已保存 · " + actionName[action] : "类型建议已提交");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent className="concept-dialog" aria-describedby={undefined}>
        <DialogTitle>
          {r ? actionName[action] + " · " + r.name : "提出语义类型"}
        </DialogTitle>
        <form className="editor" onSubmit={save}>
          {editing && (
            <>
              <div className="type-pair">
                <label>
                  类型名称
                  <Input
                    name="name"
                    required
                    maxLength={100}
                    defaultValue={r?.name}
                  />
                </label>
                <label>
                  英文名称
                  <Input name="en" maxLength={100} defaultValue={r?.en} />
                </label>
              </div>
              <label>
                类型定义
                <textarea
                  name="definition"
                  maxLength={3000}
                  required={action === "approve" || r?.status === "active"}
                  defaultValue={r?.definition}
                  placeholder="该类型包含哪些概念，如何与相邻类型区分？"
                />
              </label>
              <label>
                上位类型
                <select name="parent" defaultValue={r?.parent}>
                  <option value="">无上位类型</option>
                  {options.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name}
                    </option>
                  ))}
                </select>
              </label>
              {(["aliases", "positive", "negative"] as const).map((key, i) => (
                <label key={key}>
                  {["其他写法", "正例", "反例"][i]}
                  <Input
                    name={key}
                    placeholder="多项用顿号分隔"
                    defaultValue={r?.[key].join("、")}
                  />
                </label>
              ))}
            </>
          )}
          {action === "merge" && (
            <label>
              合并至
              <select name="target" required defaultValue="">
                <option value="">选择本领域已生效的类型</option>
                {options.map((i) => (
                  <option key={i.id} value={i.id}>
                    {i.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {r && (
            <>
              {["merge", "disable", "reject"].includes(action) && (
                <p className="muted">
                  涉及 {r.references} 个概念、{r.candidates} 处候选。
                  {action === "merge"
                    ? "合并后新引用会指向目标类型，无法直接撤销。"
                    : "操作后不可新增引用。"}
                  已发布的历史快照保持不变。
                </p>
              )}
              <ExpertSelect experts={experts} expert={expert} />
              <label>
                变更说明
                <Input
                  name="note"
                  maxLength={1000}
                  defaultValue={source ? "依据建模建议 " + source : ""}
                  placeholder="可选，记录审核依据"
                />
              </label>
            </>
          )}
          {error && <Feedback error={error} />}
          <div className="actions">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={close}
            >
              取消
            </Button>
            <Button disabled={busy || (!!r && !experts.length)}>
              {r
                ? action === "edit"
                  ? "保存修改"
                  : "确认" + actionName[action]
                : "提交建议"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CheckResults({
  result,
  domain,
  done,
  again,
}: {
  result: Generation;
  domain: string;
  done: (ids: string[], note: string, focus?: CheckReport) => void;
  again: () => void;
}) {
  const pages = usePages();
  const [selected, select] = useState(0);
  const rows = result.decisions;
  const start = (pages.page - 1) * pages.size;
  const index =
    selected >= start && selected < start + pages.size ? selected : start;
  const current = rows[index];
  const reused = rows.filter((r) => r.outcome === "reuse").length;
  const note =
    "分析 " +
    result.segments +
    " 段 · 复用 " +
    reused +
    " 项 · 跳过 " +
    result.skipped +
    " 项";
  return (
    <div className="split type-split">
      <section className="list-pane" aria-label="本次查重">
        <div className="heading">
          <h2>语义查重 · {rows.length} 项</h2>
          <div className="actions">
            <Button size="sm" variant="outline" onClick={again}>
              继续生成
            </Button>
            {!!result.ids.length && (
              <Button size="sm" onClick={() => done(result.ids, note)}>
                核对本批建议（{result.ids.length}）
              </Button>
            )}
          </div>
        </div>
        <p className="muted">{note}</p>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>AI 建议</th>
                <th>查重结论</th>
                <th>归入类型</th>
                <th>当前状态</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(start, start + pages.size).map((r, i) => (
                <tr
                  key={start + i}
                  data-selected={index === start + i}
                  onClick={() => select(start + i)}
                >
                  <td>
                    <button
                      className="table-title"
                      onClick={() => select(start + i)}
                    >
                      {r.proposal.name}
                    </button>
                  </td>
                  <td>
                    <CheckBadge outcome={r.outcome} />
                  </td>
                  <td>
                    {r.name}
                    <small>{r.id}</small>
                  </td>
                  <td>
                    <TypeBadge status={r.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager
          pages={pages}
          data={{ page: pages.page, page_size: pages.size, total: rows.length }}
          label="查重结果分页"
        />
      </section>
      <Panel
        key={index}
        title="判断依据"
        icon={<Tags size={17} />}
        meta={current.id}
      >
        <div className="title-row">
          <h2 className="lemma">{current.name}</h2>
          <CheckBadge outcome={current.outcome} />
        </div>
        <div className="actions type-actions">
          <Button
            size="sm"
            variant="outline"
            onClick={() => done([], note, current)}
          >
            {provisional(current.status) ? "专家审核" : "查看已生效类型"}
          </Button>
        </div>
        <CheckDetails report={current} domain={domain} />
      </Panel>
    </div>
  );
}

function Generate({
  root,
  domain,
  refresh,
  initial,
  data,
  done,
  close,
}: {
  root: string;
  domain: string;
  refresh: () => void;
  data: Index;
  initial: string;
  done: (ids: string[], note: string, focus?: CheckReport) => void;
  close: () => void;
}) {
  const [docs, choose] = useState<string[]>(
      data.documents.some((v) => v.id === initial) ? [initial] : [],
    ),
    [text, setText] = useState(""),
    [result, setResult] = useState<Generation>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function run() {
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      const response = await post<Generation>(root + "/generate", {
        documents: docs,
        text,
      });
      setResult(response);
      refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  if (result?.decisions.length)
    return (
      <CheckResults
        result={result}
        domain={domain}
        done={done}
        again={() => setResult(undefined)}
      />
    );
  return (
    <div className="split">
      <section>
        <h2>AI 生成语义类型</h2>
        <p className="muted">选择本领域已解析的文档，或粘贴代表性原文。</p>
        <h4>选择文档 · 已选 {docs.length} 份</h4>
        <CorpusPicker
          items={data.documents}
          selected={docs}
          choose={choose}
          disabled={busy}
          max={20}
        />
        <label className="editor">
          <h4>补充原文</h4>
          <textarea
            rows={6}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="粘贴含有代表性术语的段落…"
            maxLength={6000}
            disabled={busy}
          />
        </label>
      </section>
      <Panel title="生成范围" icon={<Sparkles size={16} />}>
        <h3>
          {docs.length} 份文档 · {text.length} 字补充原文
        </h3>
        <p className="type-definition">
          从所选文档均匀抽样，合计最多 8,000 字。Qwen4
          参考领域类型，生成名称、定义、正反例与原文证据。
        </p>
        <h4>语义查重</h4>
        <p className="type-definition">
          核对中英文名称和其他写法，再用 BM25 和向量检索相近类型，由 Decider
          逐项判断。同义项复用，层级关系交给专家确认，疑似重复保留待核。
        </p>
        <p className="muted">
          仅接收可定位原文的建议。新类型经专家审核后生效。
        </p>
        {result && !result.decisions.length && !busy && (
          <Feedback
            text={
              "分析 " +
              result.segments +
              " 段，跳过 " +
              result.skipped +
              " 项。没有可核对的建议，请补充原文。"
            }
          />
        )}
        {error && <Feedback error={error} />}
        <div className="actions type-actions">
          <Button
            disabled={busy || (!docs.length && !text.trim())}
            onClick={run}
          >
            {busy ? "正在生成并查重…" : "生成类型建议"}
          </Button>
          <Button disabled={busy} onClick={close} variant="outline">
            取消
          </Button>
        </div>
      </Panel>
    </div>
  );
}

function Events({
  root,
  revision,
  items,
}: {
  root: string;
  revision: number;
  items: Entry[];
}) {
  const pages = usePages(),
    [selected, select] = useState<Event>();
  const { data, error } = useData<Paged<Event>>(
    root + "/history?" + params({ page: pages.page, page_size: pages.size }),
    revision,
  );
  if (!data) return <Feedback error={error} />;
  return (
    <section className="list-pane" aria-label="类型变更记录">
      <h2 className="section-title">
        <History size={18} />
        类型变更记录
      </h2>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {["操作时间", "语义类型", "操作", "操作人", "变更说明", ""].map(
                (s) => (
                  <th key={s}>{s}</th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {data.items.map((e) => (
              <tr key={e.seq}>
                <td>{stamp(e.created)}</td>
                <td>{e.snapshot.name}</td>
                <td>{actionName[e.action]}</td>
                <td>{e.actor}</td>
                <td>{e.note || "—"}</td>
                <td>
                  <button className="text-link" onClick={() => select(e)}>
                    详情
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!data.total && <Feedback text="还没有变更记录。" />}
      <Pager pages={pages} data={data} label="变更记录分页" />
      {selected && (
        <Dialog open onOpenChange={() => select(undefined)}>
          <DialogContent
            className="concept-dialog"
            aria-describedby={undefined}
          >
            <DialogTitle>
              {actionName[selected.action]} · {stamp(selected.created)}
            </DialogTitle>
            <Summary record={selected.snapshot} items={items} />
            <p>
              {selected.actor}　{selected.note}
            </p>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

export function SemanticTypes({
  catalog,
  initial,
  suggestion,
  domain,
  team,
  revision,
  refresh,
  notify,
  scope,
}: {
  catalog: Catalog;
  initial: string;
  suggestion?: string;
  domain: string;
  team: string;
  revision: number;
  refresh: () => void;
  notify: Notify;
  scope: (id: string) => void;
}) {
  const root = "/domains/" + encodeURIComponent(domain) + "/types";
  const proposal = useData<Suggestion>(
    suggestion?.startsWith("MS-")
      ? "/domains/" + encodeURIComponent(domain) + "/modeling/" + suggestion
      : null,
    revision,
  ).data;
  const { data, error } = useData<Index>(root, revision);
  const [selected, select] = useState(""),
    [generated, setGenerated] = useState<string[] | null>(null),
    [tab, setTab] = useState(initial.startsWith("CV-") ? "generate" : ""),
    [action, setAction] = useState(""),
    [expert, setExpert] = useState(""),
    [q, search] = useState(initial.startsWith("ST-") ? initial : ""),
    [filter, setFilter] = useState(""),
    [origin, setOrigin] = useState(""),
    [checked, setChecked] = useState(new Set<string>()),
    [batch, setBatch] = useState<Entry[]>([]),
    [review, setReview] = useState<ReviewBatch>(),
    [updated, setUpdated] = useState<{ base?: Index; items: Entry[] }>();
  const pages = usePages();
  // Show confirmed changes immediately, until the refreshed index arrives.
  const items =
    updated && updated.base === data ? updated.items : data?.items || [];
  const experts = catalog.members.filter(
    (m) => m.team === team && ["领域专家", "专家"].includes(m.role),
  );
  const count = items.filter((i) => provisional(i.status)).length;
  const mode =
    tab ||
    (initial.startsWith("ST-")
      ? provisional(items.find((i) => i.id === initial)?.status || "")
        ? "pending"
        : "list"
      : "") ||
    (!items.some((i) => i.status === "active") && count ? "pending" : "list");
  const pending = mode === "pending";
  const statuses = pending
    ? ["pending", "hold"]
    : ["active", "disabled", "merged", "rejected"];
  const scoped = items.filter(
    (i) =>
      statuses.includes(i.status) && (!generated || generated.includes(i.id)),
  );
  const origins = Array.from(
    new Set([origin, ...scoped.map((i) => i.origin)].filter(Boolean)),
  ).sort();
  const filtered = scoped.filter(
    (i) =>
      (!origin || i.origin === origin) &&
      (!filter || i.status === filter) &&
      [i.name, i.id, i.en, ...i.aliases]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  // Reviews can remove a row or move it to the top. Follow the selected ID.
  const selectedIndex = filtered.findIndex((i) => i.id === selected);
  const page =
    selectedIndex >= 0
      ? Math.floor(selectedIndex / pages.size) + 1
      : Math.max(
          1,
          Math.min(Math.ceil(filtered.length / pages.size), pages.page),
        );
  const start = (page - 1) * pages.size;
  const rows = filtered.slice(start, start + pages.size);
  const currentIndex = selectedIndex >= 0 ? selectedIndex : start;
  const current = filtered[currentIndex];
  const suggested =
    proposal?.status === "transferred" &&
    proposal.fields.kind === "parent" &&
    current?.id === proposal.destination?.id
      ? proposal
      : undefined;
  const applicable =
    suggested &&
    !suggested.stale &&
    suggested.basis.type?.revision === current?.revision;
  const reviewed = useRef(new Set<string>());
  const selectedRow = useRef<HTMLTableRowElement>(null);
  useEffect(() => {
    selectedRow.current?.scrollIntoView({
      block: "nearest",
      inline: "nearest",
    });
  }, [data, selected]);
  const picked = filtered.filter((i) => checked.has(i.id));
  const pageChecked = rows.filter((i) => checked.has(i.id)).length;
  function toggle(records: Entry[], value: boolean) {
    const next = new Set(checked);
    for (const r of records) {
      if (value) next.add(r.id);
      else next.delete(r.id);
    }
    setChecked(next);
  }
  function resetSelection() {
    reviewed.current.clear();
    setChecked(new Set());
    pages.reset();
    select("");
  }
  function finishDelete(ids: string[]) {
    const deleted = new Set(ids);
    setUpdated({ base: data, items: items.filter((i) => !deleted.has(i.id)) });
    setBatch([]);
    setChecked(new Set());
    setTab("pending");
    if (deleted.has(selected)) select("");
    if (generated) setGenerated(generated.filter((id) => !deleted.has(id)));
    if (
      origin &&
      !scoped.some((i) => i.origin === origin && !deleted.has(i.id))
    ) {
      setOrigin("");
      pages.reset();
    } else {
      pages.setPage(
        Math.max(
          1,
          Math.min(
            page,
            Math.ceil((filtered.length - ids.length) / pages.size),
          ),
        ),
      );
    }
    refresh();
    notify("已删除 " + ids.length + " 条建议");
  }
  const details = useData<Detail>(
    current && ["pending", "list"].includes(mode)
      ? root + "/" + current.id
      : null,
    revision,
  );
  function change(view: string) {
    setTab(view);
    setGenerated(null);
    setExpert("");
    resetSelection();
    setOrigin("");
    search("");
    setFilter("");
    setAction("");
  }
  function finishReview(saved: Entry[], note: string, editing = false) {
    const changes = new Map(saved.map((r) => [r.id, r]));
    setTab("pending");
    setReview(undefined);
    setAction("");
    setExpert(saved[0].reviewer || "");
    setUpdated({
      base: data,
      items: items.map((i) =>
        changes.has(i.id) ? { ...i, ...changes.get(i.id) } : i,
      ),
    });
    if (editing) {
      select(saved[0].id);
    } else {
      // Keep an unselected current row, or continue past the reviewed rows and wrap.
      const remaining = filtered
        .slice(currentIndex)
        .concat(filtered.slice(0, currentIndex))
        .filter((i) => !changes.has(i.id));
      const next = remaining.find((i) => !reviewed.current.has(i.id));
      if (!next) reviewed.current.clear();
      for (const r of saved)
        if (provisional(r.status)) reviewed.current.add(r.id);
      select((next || remaining[0])?.id || "");
      toggle(saved, false);
      if (generated) setGenerated(generated.filter((id) => !changes.has(id)));
    }
    notify(note);
    refresh();
  }
  const done: Mutate = (r, note) => {
    if (pending && action !== "suggest") {
      finishReview([r], note, action === "edit");
      return;
    }
    change(provisional(r.status) ? "pending" : "list");
    select(r.id);
    notify(note);
    refresh();
  };
  return (
    <>
      <div className="context">
        <Layers size={15} />
        <span>领域</span>
        <select
          aria-label="当前领域"
          value={domain}
          onChange={(e) => {
            const chosen = e.target.value;
            const l = catalog.libraries.find((i) => i.domain === chosen);
            if (l) scope(l.id);
            go("types", chosen);
          }}
        >
          {catalog.domains.map((d) => (
            <option value={d.id} key={d.id}>
              {d.name}
            </option>
          ))}
        </select>
      </div>
      <div className="hero">
        <div>
          <h1>语义类型</h1>
          <p>
            领域内 {catalog.libraries.filter((l) => l.domain === domain).length}{" "}
            个词库共享
          </p>
        </div>
        <div className="actions">
          <Button variant="outline" onClick={() => change("generate")}>
            <Sparkles />
            AI 生成
          </Button>
          <Button onClick={() => setAction("suggest")}>
            <Plus />
            提出类型
          </Button>
        </div>
      </div>
      <nav className="tabs" aria-label="领域类型页签">
        {[
          ["list", "类型列表"],
          ["pending", "待审核建议"],
          ["history", "变更记录"],
        ].map(([id, label]) => (
          <button
            key={id}
            aria-current={mode === id ? "page" : undefined}
            onClick={() => change(id)}
          >
            {label}
            {id === "pending" && <small>{count}</small>}
          </button>
        ))}
      </nav>
      {!data ? (
        <Feedback error={error} />
      ) : mode === "history" ? (
        <Events items={items} root={root} revision={revision} />
      ) : mode === "generate" ? (
        <Generate
          initial={initial}
          domain={domain}
          refresh={refresh}
          data={data}
          root={root}
          close={() => change("")}
          done={(ids, note, focus) => {
            change(focus?.status === "active" ? "list" : "pending");
            if (focus) search(focus.id);
            setGenerated(ids.length ? ids : null);
            notify(note);
          }}
        />
      ) : (
        <div className="split type-split">
          <section
            className="list-pane"
            aria-label={pending ? "待审核建议" : "类型列表"}
          >
            {generated && (
              <div className="heading">
                <strong>本批待处理 · {generated.length} 项</strong>
                <button className="text-link" onClick={() => change("pending")}>
                  查看全部建议
                </button>
              </div>
            )}
            <div className="toolbar">
              <SearchBox
                value={q}
                hint="搜索类型名称、别名或 ID"
                onChange={(s) => {
                  search(s);
                  resetSelection();
                }}
              />
              <select
                aria-label="类型状态"
                value={filter}
                onChange={(e) => {
                  setFilter(e.target.value);
                  resetSelection();
                }}
              >
                <option value="">全部状态</option>
                {statuses.map((s) => (
                  <option key={s} value={s}>
                    {statusName[s]}
                  </option>
                ))}
              </select>
              {pending && (
                <>
                  <select
                    aria-label="建议来源"
                    value={origin}
                    onChange={(e) => {
                      setOrigin(e.target.value);
                      resetSelection();
                    }}
                  >
                    <option value="">全部来源</option>
                    {origins.map((o) => (
                      <option key={o} value={o}>
                        {o}
                      </option>
                    ))}
                  </select>
                  <Button
                    size="sm"
                    variant="outline"
                    className="delete-suggestions"
                    disabled={!picked.length || !experts.length}
                    onClick={() => setBatch(picked)}
                  >
                    <Trash2 />
                    批量删除{picked.length ? `（${picked.length}）` : ""}
                  </Button>
                </>
              )}
              {(q || origin || filter) && (
                <button
                  className="text-link"
                  onClick={() => {
                    search("");
                    setFilter("");
                    setOrigin("");
                    resetSelection();
                  }}
                >
                  清除
                </button>
              )}
            </div>
            {pending && !!picked.length && (
              <div className="type-selection">
                <span aria-live="polite">已选 {picked.length} 条</span>
                {picked.length < filtered.length && (
                  <button
                    className="text-link"
                    onClick={() => toggle(filtered, true)}
                  >
                    选择全部 {filtered.length} 条
                  </button>
                )}
                <button
                  className="text-link"
                  onClick={() => setChecked(new Set())}
                >
                  取消选择
                </button>
                <BatchReviewActions
                  records={picked}
                  disabled={!experts.length}
                  open={setReview}
                />
              </div>
            )}
            <div
              className="table-scroll"
              key={JSON.stringify([mode, q, origin, filter, page, pages.size])}
            >
              <table>
                <thead>
                  <tr>
                    {pending && (
                      <th className="type-check">
                        <input
                          type="checkbox"
                          aria-label="全选本页建议"
                          disabled={!rows.length}
                          checked={!!rows.length && pageChecked === rows.length}
                          ref={(el) => {
                            if (el)
                              el.indeterminate =
                                pageChecked > 0 && pageChecked < rows.length;
                          }}
                          onChange={(e) => toggle(rows, e.target.checked)}
                        />
                      </th>
                    )}
                    <th>{pending ? "建议名称" : "类型名称"}</th>
                    <th className="type-candidates">关联候选</th>
                    <th className="type-references">引用概念</th>
                    <th>来源</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((i) => (
                    <tr
                      key={i.id}
                      ref={
                        pending && i.id === selected ? selectedRow : undefined
                      }
                      onClick={() => select(i.id)}
                      data-selected={current?.id === i.id}
                    >
                      {pending && (
                        <td
                          className="type-check"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            aria-label={"选择建议 " + i.name}
                            checked={checked.has(i.id)}
                            onChange={(e) => toggle([i], e.target.checked)}
                          />
                        </td>
                      )}
                      <td>
                        <button
                          className="table-title"
                          onClick={() => select(i.id)}
                        >
                          {i.name}
                        </button>
                        <small>{i.id}</small>
                        {pending &&
                          (i.check_outcome === "review" ||
                            i.check_outcome === "hierarchy") && (
                            <CheckBadge outcome={i.check_outcome} />
                          )}
                      </td>
                      <td className="type-candidates">{i.candidates}</td>
                      <td className="type-references">{i.references}</td>
                      <td>{i.origin}</td>
                      <td>
                        <TypeBadge status={i.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!rows.length && (
              <Feedback
                text={
                  generated?.length === 0
                    ? "本批建议已处理完毕。"
                    : q || filter || origin
                      ? "没有符合条件的类型。"
                      : pending
                        ? "暂无待审核建议。"
                        : "还没有正式类型。可通过 AI 生成或手工提出建议，再由专家审核。"
                }
              />
            )}
            <Pager
              label="语义类型分页"
              pages={{
                ...pages,
                setPage: (n) => {
                  select("");
                  pages.setPage(n);
                },
                setSize: (n) => {
                  select("");
                  pages.setSize(n);
                },
              }}
              data={{ page, page_size: pages.size, total: filtered.length }}
            />
          </section>
          {current && (
            <Panel
              key={current.id}
              title={pending ? "专家审核" : "类型详情"}
              meta={current.id}
              icon={<Tags size={17} />}
            >
              <Summary record={current} items={items} />
              <RelatedSuggestions domain={domain} target={current.id} />
              {suggested && (
                <div className="model-info">
                  <p>
                    建议上位类　
                    {items.find((t) => t.id === suggested.fields.parent)
                      ?.name || "无"}
                  </p>
                  <p>{suggested.fields.definition || current.definition}</p>
                  <p>{suggested.fields.reason}</p>
                  {applicable ? (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setAction("model")}
                    >
                      带入编辑器，保存后立即生效
                    </Button>
                  ) : (
                    <small>类型或证据已变化，请重新核对。</small>
                  )}
                </div>
              )}
              {current.disputed && current.disputed !== current.name && (
                <p className="muted">
                  原名称“{current.disputed}
                  ”已被占用。请先核对含义，合并或改名后再通过。
                </p>
              )}
              {operations[current.status]?.length > 0 && (
                <div className="actions type-actions">
                  {operations[current.status].map((a) => (
                    <Button
                      size="sm"
                      key={a}
                      variant={
                        ["approve", "restore", "resume"].includes(a)
                          ? "default"
                          : "outline"
                      }
                      onClick={() => setAction(a)}
                    >
                      {actionName[a]}
                    </Button>
                  ))}
                </div>
              )}
              {!experts.length && (
                <p className="muted">
                  当前团队没有领域专家。
                  <button className="text-link" onClick={() => go("settings")}>
                    团队设置
                  </button>
                </p>
              )}
              {details.data ? (
                <>
                  <CheckHistory data={details.data} domain={domain} />
                  <Proofs
                    key={current.id}
                    data={details.data}
                    domain={domain}
                  />
                </>
              ) : (
                <Feedback error={details.error} />
              )}
            </Panel>
          )}
        </div>
      )}
      {review && (
        <BatchReviewDialog
          batch={review}
          items={items}
          root={root}
          expertSelect={<ExpertSelect experts={experts} expert={expert} />}
          details={(r) => (
            <>
              <Summary record={r} items={items} />
              <ReviewEvidence root={root} domain={domain} record={r} />
            </>
          )}
          close={() => setReview(undefined)}
          done={(saved) =>
            finishReview(saved, "已审核 " + saved.length + " 条建议")
          }
          reload={() => {
            setReview(undefined);
            refresh();
          }}
        />
      )}
      {!!batch.length && (
        <DeleteSuggestions
          root={root}
          records={batch}
          experts={experts}
          close={() => setBatch([])}
          done={finishDelete}
          reload={() => {
            setBatch([]);
            resetSelection();
            refresh();
          }}
        />
      )}
      {action && (action !== "model" || applicable) && (
        <Form
          root={root}
          source={action === "model" ? suggested?.id : undefined}
          action={action === "model" ? "edit" : action}
          record={
            action === "suggest"
              ? undefined
              : action === "model" && suggested
                ? {
                    ...current,
                    parent: suggested.fields.parent,
                    definition:
                      suggested.fields.definition || current.definition,
                  }
                : current
          }
          experts={experts}
          expert={pending ? expert : undefined}
          items={items}
          done={done}
          close={() => setAction("")}
        />
      )}
    </>
  );
}
