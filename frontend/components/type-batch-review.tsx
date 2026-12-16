"use client";

import { useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import { message, post } from "@/lib/api";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { Feedback } from "./shared";
import type { Entry } from "./semantic-types";

const labels = {
  approve: "通过",
  hold: "保留待核",
  reject: "驳回",
  merge: "合并",
  resume: "重新提审",
};
type Decision = keyof typeof labels;
export const reviewActions: Record<string, Decision[]> = {
  pending: ["merge", "hold", "reject", "approve"],
  hold: ["merge", "reject", "resume"],
};
const actions = Object.keys(labels) as Decision[];
export type ReviewBatch = { records: Entry[]; initial: Decision | "" };
type Draft = Pick<Entry, "name" | "definition"> & { action: Decision | "" };

function accepts(record: Entry, action: Decision) {
  return reviewActions[record.status].includes(action);
}

export function BatchReviewActions({
  records,
  disabled,
  open,
}: {
  records: Entry[];
  disabled: boolean;
  open: (batch: ReviewBatch) => void;
}) {
  return (
    <div
      className="actions batch-actions"
      role="group"
      aria-label="批量审核操作"
    >
      <Button
        size="sm"
        disabled={disabled}
        onClick={() => open({ records, initial: "" })}
      >
        批量审核
      </Button>
      {actions
        .filter((a) => records.some((r) => accepts(r, a)))
        .map((a) => (
          <Button
            key={a}
            variant="outline"
            size="sm"
            disabled={disabled}
            onClick={() => open({ records, initial: a })}
          >
            {a === "hold" ? "批量待核" : "批量" + labels[a]}
          </Button>
        ))}
    </div>
  );
}

function issue(record: Entry, draft: Draft, active: Set<string>) {
  if (!draft.action)
    return record.status === "hold"
      ? "待核建议需重新提审、驳回或合并"
      : "请选择审核结论";
  if (draft.action === "approve") {
    if (!draft.name.trim()) return "展开后补充类型名称";
    if (
      record.disputed &&
      record.disputed !== record.name &&
      draft.name.trim() === record.name
    )
      return "名称冲突，请展开改名或选择合并";
    if (!draft.definition.trim()) return "通过前请补充定义";
    if (record.parent && !active.has(record.parent))
      return "上位类型已失效，请先单独编辑";
  }
  return "";
}

function payload(r: Entry, draft: Draft, target: string) {
  const { action, name, definition } = draft;
  const { id, revision, en, aliases, parent, positive, negative } = r;
  return {
    id,
    revision,
    action,
    target: action === "merge" ? target : undefined,
    fields:
      action === "approve" && (definition !== r.definition || name !== r.name)
        ? { name, definition, en, aliases, parent, positive, negative }
        : undefined,
  };
}

export function BatchReviewDialog({
  batch: { records, initial },
  items,
  root,
  expertSelect,
  details,
  close,
  done,
  reload,
}: {
  batch: ReviewBatch;
  items: Entry[];
  root: string;
  expertSelect: React.ReactNode;
  details: (record: Entry) => React.ReactNode;
  close: () => void;
  done: (saved: Entry[]) => void;
  reload: () => void;
}) {
  const [drafts, setDrafts] = useState<Draft[]>(() =>
    records.map((r) => ({
      name: r.name,
      definition: r.definition,
      action: initial && accepts(r, initial) ? initial : "",
    })),
  );
  const [target, setTarget] = useState("");
  const [expanded, setExpanded] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const firstProblem = useRef<HTMLLIElement>(null);
  const options = items.filter((i) => i.status === "active");
  const active = new Set(options.map((i) => i.id));
  const issues = drafts.map((d, i) => issue(records[i], d, active));
  const firstInvalid = issues.findIndex(Boolean);
  const invalid = issues.filter(Boolean).length;
  const counts = actions
    .map((action) => ({
      action,
      count: drafts.filter((d) => d.action === action).length,
    }))
    .filter((c) => c.count);
  const merging = drafts.some((d) => d.action === "merge");
  const uniform =
    counts.length === 1 && counts[0].count === records.length
      ? counts[0].action
      : "";
  const ready = !invalid && (!merging || active.has(target));

  function change(index: number, patch: Partial<Draft>) {
    setError("");
    setDrafts((old) =>
      old.map((d, i) => (i === index ? { ...d, ...patch } : d)),
    );
  }
  function applyAll(action: Decision) {
    setError("");
    setDrafts((old) =>
      old.map((d, i) => ({
        ...d,
        action: accepts(records[i], action) ? action : "",
      })),
    );
  }
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !ready) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const result = await post<{ items: Entry[] }>(root + "/batch-review", {
        expert: form.get("expert"),
        note: form.get("note"),
        items: records.map((r, i) => payload(r, drafts[i], target)),
      });
      done(result.items);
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
        className="batch-review"
        showCloseButton={!busy}
        aria-describedby="batch-hint"
      >
        <div>
          <DialogTitle>批量审核 · {records.length} 条建议</DialogTitle>
          <p className="muted" id="batch-hint">
            点击名称查看例证和语义查重结果。确认提交前可逐条调整结论。
          </p>
        </div>
        <form onSubmit={submit}>
          <fieldset className="batch-settings editor" disabled={busy}>
            {expertSelect}
            <label>
              统一设置结论
              <select
                value={uniform}
                onChange={(e) => applyAll(e.target.value as Decision)}
              >
                <option disabled value="">
                  {counts.length ? "已逐条设置" : "选择后应用到全部"}
                </option>
                {actions
                  .filter((a) => records.some((r) => accepts(r, a)))
                  .map((a) => (
                    <option key={a} value={a}>
                      {labels[a]}
                    </option>
                  ))}
              </select>
            </label>
            {merging && (
              <label>
                合并至
                <select
                  required
                  value={target}
                  onChange={(e) => {
                    setTarget(e.target.value);
                    setError("");
                  }}
                >
                  <option value="">选择已生效类型</option>
                  {options.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {merging && (
              <p className="batch-warning">
                {options.length
                  ? "所有选择合并的建议将指向同一目标，合并后无法直接撤销。"
                  : "当前领域没有已生效类型，请改选其他结论。"}
              </p>
            )}
          </fieldset>
          <div className="batch-list">
            <div className="batch-columns" aria-hidden="true">
              <span>建议名称</span>
              <span>类型定义</span>
              <span>来源</span>
              <span>审核结论</span>
            </div>
            <ul aria-label="待审核明细">
              {records.map((r, i) => {
                const d = drafts[i];
                const open = expanded === r.id;
                const preview =
                  d.action === "approve"
                    ? {
                        ...r,
                        name: d.name.trim() || r.name,
                        definition: d.definition,
                      }
                    : r;
                return (
                  <li
                    key={r.id}
                    ref={i === firstInvalid ? firstProblem : undefined}
                  >
                    <div className="batch-columns">
                      <div>
                        <button
                          type="button"
                          className="batch-name text-link"
                          aria-expanded={open}
                          onClick={() => setExpanded(open ? "" : r.id)}
                        >
                          <ChevronRight size={15} />
                          {preview.name}
                        </button>
                        {preview.name !== r.name && (
                          <small>原名 · {r.name}</small>
                        )}
                        <small>
                          {r.status === "hold" ? "保留待核" : "待审核"} ·{" "}
                          {r.candidates} 处候选 · {r.references} 个概念
                        </small>
                      </div>
                      {d.action === "approve" ? (
                        <textarea
                          aria-label={r.name + "的类型定义"}
                          value={d.definition}
                          rows={2}
                          disabled={busy}
                          maxLength={3000}
                          required
                          placeholder="补充类型定义"
                          onChange={(e) =>
                            change(i, { definition: e.target.value })
                          }
                        />
                      ) : (
                        <p className="batch-definition">
                          {r.definition || "尚无定义"}
                        </p>
                      )}
                      <span className="batch-source">{r.origin}</span>
                      <select
                        aria-label={r.name + "的审核结论"}
                        value={d.action}
                        disabled={busy}
                        onChange={(e) =>
                          change(i, { action: e.target.value as Decision })
                        }
                      >
                        <option value="" disabled>
                          请选择
                        </option>
                        {actions
                          .filter((a) => accepts(r, a))
                          .map((a) => (
                            <option key={a} value={a}>
                              {labels[a]}
                            </option>
                          ))}
                      </select>
                    </div>
                    {issues[i] && <p className="batch-warning">{issues[i]}</p>}
                    {open && (
                      <div className="batch-detail">
                        {d.action === "approve" && (
                          <label>
                            类型名称
                            <Input
                              value={d.name}
                              disabled={busy}
                              required
                              maxLength={100}
                              onChange={(e) =>
                                change(i, { name: e.target.value })
                              }
                            />
                          </label>
                        )}
                        {details(preview)}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
          <div className="batch-footer">
            <Input
              name="note"
              aria-label="审核说明"
              placeholder="审核说明（可选，逐条记入变更记录）"
              maxLength={1000}
              disabled={busy}
            />
            {error && <Feedback error={error} />}
            <div className="actions">
              <span aria-live="polite">
                {counts
                  .map(({ action, count }) => labels[action] + " " + count)
                  .join(" · ")}
              </span>
              {!!invalid && (
                <button
                  type="button"
                  className="text-link batch-warning"
                  onClick={() =>
                    firstProblem.current?.scrollIntoView({ block: "center" })
                  }
                >
                  {invalid} 条待完善
                </button>
              )}
              {error && (
                <Button type="button" variant="outline" onClick={reload}>
                  刷新列表
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={close}
              >
                取消
              </Button>
              <Button type="submit" disabled={!ready || busy}>
                {busy ? "正在提交…" : "确认提交 " + records.length + " 条"}
              </Button>
            </div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
