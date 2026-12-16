"use client";

import { useState } from "react";
import { useData, type Candidate, type SemanticType } from "@/lib/api";
import { Input } from "./ui/input";
import { Quote } from "./shared";
import {
  OperationDialog,
  TargetPicker,
  type Members,
  ownership,
} from "./lifecycle";

const labels = {
  alias: "改归已有概念",
  new: "新建独立概念",
  hold: "退回待核",
  exclude: "排除候选",
  restore: "恢复审校",
  cancel: "取消更正",
};
type Action = keyof typeof labels;
const choices = Object.keys(labels) as Action[];
function allowed(c: Candidate, a: Action) {
  if (c.status === "excluded") return a === "restore";
  return a !== "restore" && (a !== "cancel" || !!c.correction);
}
function draft(c: Candidate) {
  return {
    action: (c.status === "excluded"
      ? "restore"
      : c.status === "pending" || c.status === "hold"
        ? "new"
        : "alias") as Action,
    name: c.term,
    definition: c.term,
    ownTarget: false,
    target: "",
    semantic_type: c.type_context.selected?.name || c.advice.type || "领域术语",
  };
}
export function CandidateBatch({
  lib,
  members,
  rows,
  close,
  done,
  reload,
}: {
  lib: string;
  members: Members;
  rows: Candidate[];
  close: () => void;
  done: () => void;
  reload: () => void;
}) {
  const [edits, set] = useState(() => rows.map(draft)),
    [target, choose] = useState(""),
    [formType, setFormType] = useState("同义词");
  const hasAlias = edits.some((d) => d.action === "alias");
  const sharedAlias = edits.some((d) => d.action === "alias" && !d.ownTarget);
  const types = useData<{ items: SemanticType[] }>(
    edits.some((d) => d.action === "new")
      ? "/libraries/" + lib + "/types"
      : null,
  );
  const single = rows.length === 1;
  const published = rows.some((c) => c.status === "published");
  const uniform = edits.every((d) => d.action === edits[0].action)
    ? edits[0].action
    : "";
  function update(index: number, patch: Partial<ReturnType<typeof draft>>) {
    set((old) => old.map((d, i) => (i === index ? { ...d, ...patch } : d)));
  }
  const payload = {
    items: rows.map((c, i) => {
      const d = edits[i];
      return {
        id: c.id,
        revision: c.revision,
        action: d.action,
        ...(d.action === "new"
          ? {
              name: d.name,
              definition: d.definition,
              semantic_type: d.semantic_type,
            }
          : d.action === "alias"
            ? {
                concept_id: d.ownTarget ? d.target : target,
                form_type: formType,
              }
            : {}),
      };
    }),
  };
  const title = single
    ? rows[0].status === "excluded"
      ? "恢复审校"
      : ["pending", "hold"].includes(rows[0].status)
        ? "候选审校"
        : "纠正归属"
    : "批量处理 · " + rows.length + " 条";
  return (
    <OperationDialog
      {...{ lib, members, close, done, reload, payload, title }}
      mode="review"
    >
      <p className="operation-hint">
        {published
          ? "发布涉及这次更正的概念草稿后，新归属才生效。取消更正会保留当前发布版的归属。"
          : "仅处理所选原文位置，同一处候选在其他任务中同步更新。"}
      </p>
      {!single && (
        <label className="uniform-action">
          统一处理方式
          <select
            value={uniform}
            onChange={(e) => {
              const action = e.target.value as Action;
              set((old) => old.map((d) => ({ ...d, action })));
            }}
          >
            <option value="" disabled>
              逐条指定
            </option>
            {choices
              .filter((a) => rows.every((c) => allowed(c, a)))
              .map((a) => (
                <option key={a} value={a}>
                  {labels[a]}
                </option>
              ))}
          </select>
        </label>
      )}
      {hasAlias && (
        <div className="batch-target">
          {sharedAlias && (
            <TargetPicker lib={lib} value={target} change={choose} />
          )}
          <label>
            写法类型
            <select
              value={formType}
              onChange={(e) => setFormType(e.target.value)}
            >
              {["同义词", "简称", "缩写", "符号", "拼写变体", "译名"].map(
                (t) => (
                  <option key={t}>{t}</option>
                ),
              )}
            </select>
          </label>
        </div>
      )}
      <datalist id="review-types">
        {types.data?.items
          .filter((t) => ["active", "pending", "hold"].includes(t.status))
          .map((t) => (
            <option key={t.id} value={t.name} />
          ))}
      </datalist>
      {rows.map((c, i) => {
        const d = edits[i];
        return (
          <div className="decision-item" key={c.id}>
            <div className="decision-heading">
              <div>
                <b>{c.term}</b>　
                {ownership(
                  c.correction || {
                    status: c.status,
                    concept: c.concept,
                    target: c.target,
                  },
                )}
                <small>
                  {c.code} [{c.start}, {c.end}) · {c.advice.type || "未定类型"}{" "}
                  · {c.task}
                </small>
              </div>
              <select
                aria-label={"处理方式 · " + c.term}
                value={d.action}
                onChange={(e) =>
                  update(i, { action: e.target.value as Action })
                }
              >
                {choices
                  .filter((a) => allowed(c, a))
                  .map((a) => (
                    <option key={a} value={a}>
                      {labels[a]}
                    </option>
                  ))}
              </select>
            </div>
            {!single && d.action === "alias" && (
              <>
                <button
                  type="button"
                  className="text-link"
                  onClick={() => update(i, { ownTarget: !d.ownTarget })}
                >
                  {d.ownTarget ? "使用统一目标" : "为此条单独选择目标"}
                </button>
                {d.ownTarget && (
                  <TargetPicker
                    lib={lib}
                    value={d.target}
                    change={(v) => update(i, { target: v })}
                  />
                )}
              </>
            )}
            {d.action === "new" && (
              <div className="new-fields">
                <label>
                  规范名
                  <Input
                    maxLength={300}
                    required
                    value={d.name}
                    onChange={(e) => update(i, { name: e.target.value })}
                  />
                </label>
                <label>
                  语义类型
                  <Input
                    list="review-types"
                    required
                    maxLength={100}
                    value={d.semantic_type}
                    onFocus={(e) => e.target.select()}
                    onChange={(e) =>
                      update(i, { semantic_type: e.target.value })
                    }
                  />
                </label>
                <label>
                  定义
                  <Input
                    required
                    maxLength={3000}
                    value={d.definition}
                    onChange={(e) => update(i, { definition: e.target.value })}
                  />
                </label>
              </div>
            )}
            <details open={single}>
              <summary>原文证据 · {c.source}</summary>
              <Quote text={c.text} start={c.start} end={c.end} />
            </details>
          </div>
        );
      })}
    </OperationDialog>
  );
}
