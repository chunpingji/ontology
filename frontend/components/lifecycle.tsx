"use client";

import { useEffect, useState } from "react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { Feedback, Status } from "./shared";
import { AiReviewResult } from "./ai-review-result";
import {
  go,
  message,
  params,
  post,
  request,
  stamp,
  useData,
  type Candidate,
  type Catalog,
  type Concept,
  type Concepts,
  type Difference,
  type Ownership,
  type ReviewEvent,
} from "@/lib/api";

export type Members = Catalog["members"];
type Impact = {
  base: string;
  token: string;
  version?: string;
  remaining?: number;
  required?: { id: string; name: string }[];
  diffs: Difference[];
  warnings: string[];
  blockers?: string[];
  items: {
    id: string;
    term: string;
    code: string;
    source: string;
    start: number;
    end: number;
    action: string;
    before: Ownership;
    after: Ownership;
  }[];
};
const actions: Record<string, string> = {
  new: "新建独立概念",
  alias: "归入已有概念",
  hold: "保留待核",
  exclude: "排除候选",
  restore: "恢复审校",
  cancel: "取消更正",
  publish: "首次发布",
  publish_correction: "发布更正",
  discard: "撤回收录",
  retain: "维持归属",
};
export const statuses: Record<string, string> = {
  pending: "待审校",
  hold: "保留待核",
  draft: "已收录草稿",
  published: "已发布",
  correction: "有更正草稿",
  excluded: "已排除",
};

export function useChecked<T extends { id: string }>() {
  const [picked, setPicked] = useState<Record<string, T>>({});
  function toggle(rows: T[], checked: boolean) {
    setPicked((old) => {
      const next = { ...old };
      for (const row of rows) {
        if (checked) next[row.id] = row;
        else delete next[row.id];
      }
      return next;
    });
  }
  return {
    rows: Object.values(picked),
    has: (id: string) => !!picked[id],
    toggle,
    clear: () => setPicked({}),
  };
}

export function Actor({
  members,
  value,
  change,
}: {
  members: Members;
  value: string;
  change: (s: string) => void;
}) {
  return (
    <label className="actor-field">
      操作人
      <select
        aria-label="操作人"
        value={value}
        onChange={(e) => change(e.target.value)}
      >
        <option>本地审校人</option>
        {members.map((m) => (
          <option key={m.id} value={m.name}>
            {m.name} · {m.role}
          </option>
        ))}
      </select>
    </label>
  );
}

export function TargetPicker({
  lib,
  value,
  change,
}: {
  lib: string;
  value: string;
  change: (id: string) => void;
}) {
  const [q, search] = useState("");
  const pages = useData<Concepts>(
    "/libraries/" +
      lib +
      "/concepts?" +
      params({ working: 1, q, page_size: 100 }),
  );
  const target = pages.data?.items.find((r) => r.id === value);
  return (
    <div className="target-picker">
      <label>
        查找概念
        <Input
          placeholder="规范名、写法或概念 ID"
          value={q}
          onChange={(e) => {
            search(e.target.value);
            change("");
          }}
        />
      </label>
      <label>
        所属概念
        <select required value={value} onChange={(e) => change(e.target.value)}>
          <option value="">选择概念</option>
          {pages.data?.items.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name} · {r.type} · {r.id}
              {r.draft ? " · 草稿" : ""} · {r.definition}
            </option>
          ))}
        </select>
      </label>
      {pages.error && <Feedback error={pages.error} />}
      {pages.data && pages.data.total > 100 && (
        <small>显示前 100 项，输入更多文字可缩小范围。</small>
      )}
      {target && (
        <div className="target-info">
          <b>
            {target.name} · {target.type}
          </b>
          <small>
            {target.id} · {target.draft ? "工作草稿" : "已发布"}
          </small>
          <p>{target.definition}</p>
        </div>
      )}
    </div>
  );
}

export function ownership(s: Ownership) {
  return (
    (s.target?.name || s.concept || statuses[s.status]) +
    (s.correction ? "（拟更正）" : "")
  );
}

export function History({ c }: { c: Candidate }) {
  const { data, error } = useData<{ items: ReviewEvent[] }>(
    "/libraries/" + c.library + "/candidates/" + c.id + "/history",
    c.revision,
  );
  return (
    <details className="history">
      <summary>审校历史 {data ? "· " + data.items.length + " 条" : ""}</summary>
      {!data ? (
        <Feedback error={error} />
      ) : !data.items.length ? (
        <small>暂无可追溯的审校记录</small>
      ) : (
        data.items.map((e) => (
          <div className="history-row" key={e.revision}>
            <b>
              {e.source === "ai"
                ? "AI 审校"
                : e.source === "publish"
                  ? "版本发布"
                  : e.before.status === "draft" ||
                      e.before.status === "published" ||
                      e.before.correction
                    ? "人工纠正"
                    : "人工审校"}{" "}
              · {actions[e.action]}
            </b>
            <p>
              {ownership(e.before)} →{" "}
              {e.after.target
                ? ownership(e.after)
                : e.report?.comparisons.find((r) => r.id === e.after.concept)
                    ?.name ||
                  (e.report?.action === "new" ? c.term : ownership(e.after))}
            </p>
            <small>
              {e.before.concept || "—"} → {e.after.concept || "—"}
            </small>
            <small>
              {e.actor} · {stamp(e.created)} · {e.version} · 修订 {e.revision}
            </small>
            {e.note && <p>{e.note}</p>}
            {e.report && <AiReviewResult term={c.term} result={e.report} />}
          </div>
        ))
      )}
    </details>
  );
}

export function OwnershipInfo({
  c,
  related,
}: {
  c: Candidate;
  related?: (id: string) => void;
}) {
  return (
    <div className="ownership">
      <div className="actions">
        <Status value={c.status} />
        {c.correction && <Status value="correction" />}
        <small>
          {c.last_event
            ? (c.last_event.source === "ai"
                ? "AI 审校"
                : c.last_event.source === "publish"
                  ? "版本发布"
                  : c.last_event.previous_status === "published" ||
                      c.last_event.previous_status === "draft"
                    ? "人工纠正"
                    : "人工审校") +
              " · " +
              c.last_event.actor
            : ""}{" "}
        </small>
      </div>
      <small>
        发现类型　{c.advice.type || c.type_context.selected?.name || "未确定"}
      </small>
      {c.target && (
        <div>
          <small>
            {c.status === "published"
              ? "当前发布归属 · " + c.base
              : "当前草稿归属"}
          </small>
          <b>
            {c.target.name} · {c.target.type}
          </b>
          <small>{c.target.id}</small>
          <p>{c.target.definition}</p>
          <div className="actions">
            {related && (
              <button
                className="text-link"
                onClick={() => related(c.target!.id)}
              >
                核对同一概念的候选
              </button>
            )}
            {c.status === "draft" && (
              <button
                className="text-link"
                onClick={() => go("drafts", c.target!.id)}
              >
                查看草稿
              </button>
            )}
          </div>
        </div>
      )}
      {c.correction && (
        <div className="proposed">
          <small>待发布更正 · 基于 {c.base}</small>
          <b>{c.correction.target?.name || statuses[c.correction.status]}</b>
          {c.correction.target && (
            <small>
              {c.correction.target.type} · {c.correction.target.id}
            </small>
          )}
        </div>
      )}
      {related &&
        c.last_event?.previous_concept &&
        c.last_event.previous_concept !== c.concept && (
          <button
            className="text-link"
            onClick={() => related(c.last_event!.previous_concept!)}
          >
            核对原概念的其他候选
          </button>
        )}
    </div>
  );
}

function Snapshot({
  record,
  title,
}: {
  record: Concept | null;
  title: string;
}) {
  if (!record)
    return (
      <div>
        <small>{title}</small>—
      </div>
    );
  return (
    <div>
      <small>
        {title} · {record.type}
      </small>
      <b>
        {record.name} {record.en}
      </b>
      <p>{record.definition}</p>
      <small>
        规范名证据 {record.evidence?.length || 0} 条 · 其他写法{" "}
        {record.forms.length} 条
      </small>
      {record.forms.map((f) => (
        <div key={f.text}>
          {f.text}{" "}
          <small>
            {f.type} · {f.language} · {f.evidence.length} 条证据
          </small>
        </div>
      ))}
      {!!(
        record.evidence?.length || record.forms.some((f) => f.evidence.length)
      ) && (
        <details>
          <summary>查看证据位置</summary>
          {[
            ...(record.evidence || []),
            ...record.forms.flatMap((f) => f.evidence),
          ].map((e, i) => (
            <small key={i}>
              {e.source} · {e.unit || e.location}{" "}
              {e.start != null ? "[" + e.start + ", " + e.end + ")" : "原图"}
            </small>
          ))}
        </details>
      )}
    </div>
  );
}
export function Compare({ diff }: { diff: Difference }) {
  return (
    <div className="compare">
      <Snapshot record={diff.before} title="变更前" />
      <Snapshot record={diff.after} title="变更后" />
    </div>
  );
}
function ImpactView({ plan, previous }: { plan: Impact; previous?: Impact }) {
  const [section, show] = useState("all");
  const many = plan.items.length > 6 && plan.diffs.length > 0;
  const old = new Map(previous?.diffs.map((d) => [d.id, d]));
  const updated = previous
    ? plan.diffs.filter(
        (d) => JSON.stringify(old.get(d.id)) !== JSON.stringify(d),
      )
    : [];
  const removed =
    previous?.diffs.filter(
      (d) => !plan.diffs.some((next) => next.id === d.id),
    ) || [];
  return (
    <div className="impact">
      <div className="impact-summary">
        <b>
          {plan.base}
          {plan.version ? " → " + plan.version : ""}
        </b>
        <span>{plan.diffs.length} 个概念变更</span>
        <span>
          {plan.required?.length ? "待核对候选" : plan.items.length + " 处候选"}
        </span>
      </div>
      {previous && (
        <div className="operation-hint">
          <b>已按最新版本重新核对</b>
          {!plan.required?.length &&
            previous.items.length !== plan.items.length && (
              <p>
                受影响候选从 {previous.items.length} 处变为 {plan.items.length}{" "}
                处
              </p>
            )}
          {!!updated.length && (
            <p>
              新增或更新　{updated.map((d) => d.after?.name || d.id).join("、")}
            </p>
          )}
          {!!removed.length && (
            <p>
              移出清单　{removed.map((d) => d.after?.name || d.id).join("、")}
            </p>
          )}
        </div>
      )}
      {plan.blockers?.map((text, i) => (
        <Feedback key={i} error={text} />
      ))}
      {!!plan.warnings.length && (
        <details className="impact-warning" open={plan.warnings.length <= 3}>
          <summary>{plan.warnings.length} 项建议核对</summary>
          {plan.warnings.map((text, i) => (
            <p key={i}>{text}</p>
          ))}
        </details>
      )}
      {many && (
        <div className="actions impact-tabs">
          {[
            ["all", "全部"],
            ["links", "候选去向"],
            ["diff", "概念差异"],
          ].map(([key, label]) => (
            <Button
              size="sm"
              type="button"
              variant={section === key ? "default" : "outline"}
              key={key}
              aria-pressed={section === key}
              onClick={() => show(key)}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      {!!plan.items.length && section !== "diff" && (
        <section>
          <h3>候选去向与原文证据</h3>
          {plan.items.map((r) => (
            <div className="impact-row" key={r.id}>
              <div>
                <b>{r.term}</b> · {actions[r.action]}
                <small title={r.source}>
                  {r.code} [{r.start}, {r.end}) · {r.source}
                </small>
              </div>
              <div>
                {ownership(r.before)}
                {r.before.concept && (
                  <small>
                    {statuses[r.before.status]} · {r.before.concept}
                  </small>
                )}
              </div>
              <span>→</span>
              <div>
                <b>{ownership(r.after)}</b>
                {r.after.concept && (
                  <small>
                    {statuses[r.after.status]} · {r.after.concept}
                  </small>
                )}
              </div>
            </div>
          ))}
        </section>
      )}
      {!!plan.diffs.length && section !== "links" && (
        <section>
          <h3>概念差异</h3>
          {plan.diffs.map((d) => (
            <details key={d.id} open={plan.diffs.length <= 2}>
              <summary>
                {!d.before ? "新增" : !d.after ? "撤回" : "修改"} ·{" "}
                {d.after?.name || d.before?.name}　<code>{d.id}</code>
              </summary>
              <Compare diff={d} />
            </details>
          ))}
        </section>
      )}
    </div>
  );
}

type Mode = "publish" | "discard" | "review";
export function OperationDialog({
  lib,
  members,
  mode,
  children,
  payload,
  publishIds: initialIds,
  title,
  close,
  done,
  reload,
}: {
  lib: string;
  members: Members;
  mode: Mode;
  children?: React.ReactNode;
  payload?: object;
  publishIds?: string[];
  title: string;
  close: () => void;
  done: (r: {
    count: number;
    version?: string;
    affected?: number;
    changes?: string[];
    remaining?: number;
  }) => void;
  reload: () => void;
}) {
  const [actor, setActor] = useState("本地审校人"),
    [note, setNote] = useState("");
  const [plan, show] = useState<Impact>(),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  const [attempt, again] = useState(0);
  const [previous, remember] = useState<Impact>();
  const [publishIds, setPublishIds] = useState(initialIds);
  const publishing = mode === "publish";
  const path =
    "/libraries/" +
    lib +
    {
      publish: "/publish",
      discard: "/drafts/discard",
      review: "/candidates/batch",
    }[mode];
  useEffect(() => {
    if (!publishing) return;
    const controller = new AbortController();
    const preview = publishIds
      ? post<Impact>(path + "/preview", { ids: publishIds }, controller.signal)
      : request<Impact>(path + "/preview", { signal: controller.signal });
    preview
      .then((v) => {
        if (!controller.signal.aborted) show(v);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(message(e));
      });
    return () => controller.abort();
  }, [path, publishing, publishIds, attempt]);
  const blocked =
    !!plan?.blockers?.length || (publishing && !plan?.diffs.length);
  const required = plan?.required ?? [];
  const reselect = publishIds && !plan && !!error;
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy || blocked) return;
    wait(true);
    fail("");
    const data = {
      ...payload,
      ...(publishIds ? { ids: publishIds } : {}),
      actor,
      note,
    };
    try {
      if (plan)
        done(await post(path, { ...data, token: plan.token, base: plan.base }));
      else show(await post<Impact>(path + "/preview", data));
    } catch (err) {
      fail(message(err));
    } finally {
      wait(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent className="lifecycle-dialog" aria-describedby={undefined}>
        <DialogTitle>
          {title}
          {publishing &&
            (publishIds
              ? publishIds.length === 1
                ? " · 单条发布"
                : " · 批量发布"
              : " · 整库发布")}
          {plan && !publishing ? " · 确认影响" : ""}
        </DialogTitle>
        <form
          onSubmit={submit}
          onKeyDown={(e) => {
            if (
              plan &&
              e.key === "Enter" &&
              e.target instanceof HTMLInputElement
            )
              e.preventDefault();
          }}
        >
          <div className="operation-body" key={plan ? "impact" : "choices"}>
            {publishing && (
              <p className="operation-hint">
                {publishIds ? (
                  <>
                    {required.length ? (
                      <>
                        已选 <b>{publishIds.length}</b> 个概念草稿，还需加入{" "}
                        <b>{required.length}</b> 个关联草稿才能发布。
                      </>
                    ) : publishIds.length === 1 && plan?.diffs[0]?.after ? (
                      <>
                        仅发布「<b>{plan.diffs[0].after.name}</b>
                        」的草稿及关联变更。
                      </>
                    ) : (
                      <>
                        本次选择 <b>{publishIds.length}</b>{" "}
                        个概念草稿，包含其关联变更。
                      </>
                    )}
                    {plan && !plan.blockers?.length && (
                      <>
                        发布后保留 <b>{plan.remaining}</b> 个草稿。
                      </>
                    )}
                  </>
                ) : (
                  "将发布当前词库的全部草稿和更正。旧版快照保持不变。"
                )}
              </p>
            )}
            {(!plan || publishing) && (
              <div className="operator-line">
                <Actor members={members} value={actor} change={setActor} />
                <label>
                  处理说明
                  <Input
                    maxLength={1000}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder={
                      mode === "review" ? "选填，再次待核时请补充说明" : "选填"
                    }
                  />
                </label>
              </div>
            )}
            {plan ? (
              <ImpactView plan={plan} previous={previous} />
            ) : publishing ? (
              !error && (
                <Feedback
                  text={publishIds ? "正在核对所选草稿…" : "正在核对全部草稿…"}
                />
              )
            ) : (
              children
            )}
            {publishing && plan && !plan.diffs.length && (
              <Feedback text="当前没有草稿变更" />
            )}
          </div>
          <div className="operation-footer">
            {error && <Feedback error={error} />}
            <div className="actions">
              {plan && !publishing && (
                <small>
                  {actor} {note ? " · " + note : ""}
                </small>
              )}
              {error && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    if (publishing && !reselect) {
                      if (plan) remember(plan);
                      show(undefined);
                      fail("");
                      reload();
                      again((v) => v + 1);
                    } else {
                      close();
                      reload();
                    }
                  }}
                >
                  {reselect
                    ? "刷新草稿列表"
                    : publishing
                      ? "重新预览"
                      : "刷新队列"}
                </Button>
              )}
              {publishIds && !!required.length && (
                <Button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setPublishIds([
                      ...publishIds,
                      ...required.map((r) => r.id),
                    ]);
                    show(undefined);
                    remember(undefined);
                    fail("");
                  }}
                >
                  加入 {required.length} 个关联草稿并重新预览
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => {
                  if (plan && !publishing) {
                    show(undefined);
                    fail("");
                  } else close();
                }}
              >
                {plan && !publishing ? "返回调整" : "取消"}
              </Button>
              {!required.length && (
                <Button type="submit" disabled={busy || blocked}>
                  {busy
                    ? "处理中…"
                    : publishing
                      ? "确认发布 " + (plan?.version || "")
                      : plan
                        ? mode === "discard"
                          ? "确认撤回"
                          : "确认保存"
                        : "预览影响"}
                </Button>
              )}
            </div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
