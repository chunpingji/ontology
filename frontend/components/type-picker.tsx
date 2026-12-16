"use client";

import { useState } from "react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Feedback } from "./shared";
import {
  message,
  post,
  useData,
  type Candidate,
  type SemanticType,
  type TypeContext,
} from "@/lib/api";
import { statusName } from "./semantic-types";

export function TypePicker({
  lib,
  value,
  change,
  candidate,
  disabled = false,
  refresh,
}: {
  lib: string;
  value: string;
  change: (v: string) => void;
  candidate?: Candidate;
  disabled?: boolean;
  refresh?: () => void;
}) {
  const [rev, bump] = useState(0),
    [adding, add] = useState(false),
    [newName, name] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const { data, error: loadError } = useData<{ items: SemanticType[] }>(
    "/libraries/" + lib + "/types",
    rev,
  );
  const list = data?.items || [],
    selected = list.find((t) => t.name === value);
  const sources = candidate?.type_context.sources.filter((s) => s.label);
  async function select(v: string, reset = false) {
    if (!candidate) {
      change(v);
      add(false);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const type = list.find((t) => t.name === v);
      const reply = await post<TypeContext>(
        "/libraries/" +
          lib +
          "/candidates/" +
          candidate.id +
          "/type?task=" +
          encodeURIComponent(candidate.type_context.task),
        reset ? {} : type ? { type_id: type.id } : { name: v },
      );
      change(reply.selected?.name || "领域术语");
      add(false);
      name("");
      bump((n) => n + 1);
      refresh?.();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="type-picker">
      <label>
        语义类型
        <select
          aria-label="语义类型"
          disabled={disabled || busy}
          value={value}
          onChange={(e) =>
            void select(e.target.value, e.target.value === "领域术语")
          }
        >
          <option value="领域术语">
            {candidate ? "按任务建议 · 未确定" : "未确定 · 领域术语"}
          </option>
          {value !== "领域术语" && !selected && (
            <option value={value}>{value}</option>
          )}
          {["active", "pending", "hold"].map((s) => (
            <optgroup key={s} label={statusName[s]}>
              {list
                .filter((i) => i.status === s)
                .map((i) => (
                  <option key={i.id} value={i.name}>
                    {i.name} · {statusName[s]}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
      </label>
      {sources?.length ? (
        <small>
          {sources.map((s) => s.task + " · " + s.label).join(" / ")}
        </small>
      ) : null}
      {candidate?.type_context.manual && (
        <button
          type="button"
          className="text-link"
          disabled={disabled || busy}
          onClick={() => select("", true)}
        >
          取消人工选择
        </button>
      )}
      {(candidate?.type_context.conflict ||
        candidate?.type_context.ambiguous) && (
        <small>来源类型存在分歧，可在此指定本处候选的类型。</small>
      )}
      {selected && (
        <details>
          <summary>查看定义 · {statusName[selected.status]}</summary>
          <p>{selected.definition || "尚未填写定义"}</p>
          {selected.positive.length > 0 && (
            <p>正例　{selected.positive.join("、")}</p>
          )}
          {selected.negative.length > 0 && (
            <p>反例　{selected.negative.join("、")}</p>
          )}
        </details>
      )}
      <button
        type="button"
        disabled={disabled || busy}
        className="text-link"
        onClick={() => add(!adding)}
      >
        {adding ? "取消提出" : "＋ 提出类型"}
      </button>
      {adding && (
        <div className="actions">
          <Input
            aria-label="建议类型名称"
            value={newName}
            maxLength={100}
            onChange={(e) => name(e.target.value)}
            placeholder="建议类型名称"
            onKeyDown={(e) => {
              if (e.key === "Enter") e.preventDefault();
            }}
          />
          <Button
            type="button"
            size="sm"
            disabled={disabled || busy || !newName.trim()}
            onClick={() => select(newName.trim())}
          >
            {candidate ? "提交并选用" : "随草稿提交"}
          </Button>
        </div>
      )}
      {candidate && (
        <small>选择后立即保存，供本处候选的人工与 AI 审校使用。</small>
      )}
      {(error || loadError) && <Feedback error={error || loadError} />}
    </div>
  );
}
