"use client";

import { useEffect, useRef, useState } from "react";
import { GitMerge, Split } from "lucide-react";
import { message, post } from "@/lib/api";
import {
  actor,
  coord,
  pretty,
  triple,
  type Board,
  type Scope,
  type Group,
  type Evidence,
  type Fact,
  type Counts,
} from "@/lib/facts";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";
import { ReviewDetail } from "./fact-review";
import { SuggestFromEvidence } from "./modeling";
import { EvidenceStart } from "./ontology-guide";

function Breakdown({ label, values }: { label: string; values: Counts }) {
  return (
    <div className="fact-breakdown">
      <small>{label}</small>
      <div>
        {Object.keys(values).length === 0
          ? "无"
          : Object.entries(values)
              .sort((a, b) => b[1] - a[1])
              .map(([k, n]) => (
                <span key={k}>
                  {pretty(k)} <b>{n}</b>
                </span>
              ))}
      </div>
    </div>
  );
}

function kind(key: string) {
  const prefix = key.split(":")[0];
  return prefix === "ontology" ? "规范谓词" : pretty(prefix);
}

function Controls({
  scope,
  items,
  board,
  group,
  done,
}: {
  scope: Scope;
  items: Evidence[];
  board: Board;
  group: Group;
  done: (target: string) => void;
}) {
  const [mode, setMode] = useState("new"),
    [name, setName] = useState(""),
    [target, setTarget] = useState(""),
    [note, setNote] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const move = mode === "new" || mode === "merge";
  async function save() {
    setBusy(true);
    setError("");
    try {
      const result = await post<{ count: number; target: string }>(
        scope.root + "/fact-groups",
        {
          expert: scope.expert,
          note,
          items: items.map(({ id, token }) => ({ id, token })),
          action: move ? "move" : mode === "reset" ? "reset" : "role",
          ...(mode === "new"
            ? { name }
            : mode === "merge"
              ? { target }
              : mode === "reset"
                ? {}
                : { role: mode }),
        },
      );
      scope.notify("已处理 " + result.count + " 条去重证据");
      done(move ? result.target : group.id);
      scope.refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="fact-controls">
      <div className="fact-line">
        <strong>已选 {items.length} 条</strong>
        <SuggestFromEvidence
          scope={scope}
          items={items}
          board={board}
          group={group}
        />
        <EvidenceStart
          domain={scope.domain}
          rows={board.items.filter((r) =>
            items.some((i) => i.rows.includes(r.id)),
          )}
        />
      </div>
      <details>
        <summary>调整归组或标注（可选）</summary>
        <div className="fact-line">
          <select
            aria-label="证据操作"
            value={mode}
            onChange={(e) => setMode(e.target.value)}
          >
            <option value="new">新建义项 / 拆分</option>
            <option value="merge">合并到已有组</option>
            <option value="counter">标记反例</option>
            <option value="dispute">标记分歧</option>
            <option value="neutral">仅作语境</option>
            <option value="auto">取消证据标注</option>
            <option value="reset">恢复自动归组</option>
          </select>
          {mode === "new" && (
            <Input
              aria-label="规范名"
              maxLength={100}
              placeholder="填写义项规范名"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          )}
          {mode === "merge" && (
            <select
              value={target}
              aria-label="合并目标"
              onChange={(e) => setTarget(e.target.value)}
            >
              <option value="">选择目标组</option>
              {Object.entries(board.labels)
                .filter(([id]) => id !== group.id)
                .map(([id, label]) => (
                  <option key={id} value={id}>
                    {label} · {kind(id)}
                  </option>
                ))}
            </select>
          )}
        </div>
        <div className="fact-line">
          <Input
            maxLength={1000}
            aria-label="处理依据"
            placeholder="填写归组或标注依据（必填）"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <Button
            disabled={
              busy ||
              !scope.expert ||
              !note.trim() ||
              (mode === "new" && !name.trim()) ||
              (mode === "merge" && !target)
            }
            size="sm"
            onClick={save}
          >
            {mode === "merge" ? (
              <GitMerge />
            ) : mode === "new" ? (
              <Split />
            ) : null}
            应用到所选证据
          </Button>
        </div>
        <small>
          同一证据的全部任务记录共享标注。
          {(move || mode === "reset") && "更换义项后重新按审核结果统计。"}
          {mode === "counter" && "反例须有人工审核记录，驳回不会自动成为反例。"}
        </small>
      </details>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function GroupDetail({
  scope,
  board,
  group,
  pick,
  open,
}: {
  scope: Scope;
  board: Board;
  group: Group;
  pick: (id: string) => void;
  open: (f: Fact) => void;
}) {
  const [checked, select] = useState<string[]>([]);
  const s = group.stats;
  const records = new Map(board.items.map((r) => [r.id, r]));
  const items = board.evidence.filter((e) => e.group === group.id);
  const selected = items.filter((e) => checked.includes(e.id));
  return (
    <div className="fact-scroll fact-pad">
      <div className="fact-line">
        <h2>{group.name}</h2>
        <span className="fact-tag">{kind(group.id)}</span>
        <small>
          {s.rows} 行 · 去重 {s.distinct} 条 · {s.positions} 个谓词位置 ·{" "}
          {s.documents} 份文档 · {s.families} 个来源家族
        </small>
      </div>
      <div className="fact-counts">
        <Breakdown label="证据结论" values={s.classifications} />
        <Breakdown label="原文表达" values={s.expressions} />
        <Breakdown label="主宾类型 · 行" values={s.types} />
        <Breakdown label="极性和语气" values={s.contexts} />
        <Breakdown label="抽取方式 · 行" values={s.methods} />
        <Breakdown label="谓词映射 · 行" values={s.mappings} />
      </div>
      <p className="fact-info">
        支持来自 {s.support_families} 个来源家族、{s.support_documents} 份文档、
        {s.support_positions} 个位置。
        {s.classifications.counter > 0 && (
          <>
            反例来自 {s.counter_families} 个来源家族、{s.counter_documents}{" "}
            份文档、{s.counter_positions} 个位置。
          </>
        )}
        仅统计经人工确认、有原文谓词的肯定陈述。否定、计划、推测、条件和结构归纳仅保留语境。
      </p>
      <label className="fact-line">
        <input
          type="checkbox"
          checked={selected.length === items.length}
          onChange={(e) => select(e.target.checked ? group.evidence : [])}
        />
        选择本组当前范围的 {items.length} 条去重证据
      </label>
      {!selected.length && (
        <p className="fact-info">
          勾选同一含义的原文证据后，可直接发起建模建议，无需先拆分或合并。
        </p>
      )}
      {selected.length > 0 && (
        <Controls
          scope={scope}
          board={board}
          group={group}
          items={selected}
          done={(id) => {
            select([]);
            pick(id);
          }}
        />
      )}
      <div className="fact-evidences">
        {items.map((item) => {
          const sourceRows = item.rows.map((id) => records.get(id)!);
          const first = sourceRows[0];
          return (
            <div key={item.id} className="fact-evidence">
              <div className="fact-line">
                <label className="fact-line">
                  <input
                    type="checkbox"
                    checked={checked.includes(item.id)}
                    onChange={(e) =>
                      select(
                        e.target.checked
                          ? [...checked, item.id]
                          : checked.filter((id) => id !== item.id),
                      )
                    }
                  />
                  <strong>{triple(first.statement)}</strong>
                </label>
                <span className="fact-tag" data-state={item.classification}>
                  {pretty(item.classification)}
                </span>
                <span>
                  {first.statement.polarity} · {first.statement.modality}
                </span>
              </div>
              <small>
                {coord(first.statement.predicate)} · {first.name} ·{" "}
                {first.corpus_version}　当前 {item.rows.length} / 全部{" "}
                {item.total_rows} 行
              </small>
              {item.conflict && (
                <p className="fact-warning">
                  不同来源的审核或映射有分歧，请核对各任务原文。
                </p>
              )}
              {item.note && (
                <p>
                  {actor(scope.catalog, item.actor)} · {pretty(item.role)}　
                  {item.note}
                </p>
              )}
              <div className="fact-line">
                {sourceRows.map((r) => (
                  <button
                    className="text-link"
                    key={r.id}
                    onClick={() => open(r)}
                  >
                    {r.task} · {pretty(r.source)} · {pretty(r.status)} ↗
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function GroupList({
  board,
  scope,
  initial,
}: {
  board: Board;
  scope: Scope;
  initial: string;
}) {
  const origin = board.items.find((r) => r.id === initial || r.ref === initial);
  const [key, pick] = useState(
    board.evidence.find((i) => i.id === origin?.evidence_id)?.group || "",
  );
  const [review, open] = useState<Fact>();
  const current = board.groups.find((g) => g.id === key) || board.groups[0];
  const focus = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    focus.current?.scrollIntoView({ block: "nearest" });
  }, [current.id]);
  return (
    <div className="fact-split">
      <section className="fact-list">
        <div className="fact-bar">
          <strong>谓词与义项</strong>
          <small>按独立位置排序 · {board.groups.length} 组</small>
        </div>
        <div className="fact-scroll">
          {board.groups.map((g) => (
            <button
              className="fact-row"
              ref={g === current ? focus : null}
              key={g.id}
              aria-pressed={g === current}
              onClick={() => {
                pick(g.id);
                scope.focusFact(
                  board.evidence.find((i) => i.group === g.id)?.rows[0] || "",
                );
              }}
            >
              <div className="fact-line">
                <strong>{g.name}</strong>
                <small>{kind(g.id)}</small>
                <span className="fact-tag">{g.stats.positions} 个位置</span>
              </div>
              <div className="fact-line">
                <small>
                  {g.stats.rows} 行 · 去重 {g.stats.distinct} 条 ·{" "}
                  {g.stats.documents} 份文档
                </small>
                <small>
                  支持 {g.stats.classifications.support || 0} · 反例{" "}
                  {g.stats.classifications.counter || 0} · 分歧{" "}
                  {g.stats.classifications.dispute || 0}
                </small>
              </div>
            </button>
          ))}
        </div>
      </section>
      <section className="fact-main">
        <div className="fact-bar">
          <strong>原文证据与归组</strong>
          <small>归组只在本领域的证据分析中生效</small>
        </div>
        <GroupDetail
          group={current}
          key={current.id}
          board={board}
          scope={scope}
          pick={pick}
          open={(r) => {
            scope.focusFact(r.id);
            open(r);
          }}
        />
      </section>
      <Dialog
        open={!!review}
        onOpenChange={(v) => {
          if (!v) open(undefined);
        }}
      >
        <DialogContent className="fact-import" aria-describedby={undefined}>
          <DialogTitle>原文核对</DialogTitle>
          {review && (
            <ReviewDetail
              row={review}
              scope={scope}
              next={() => open(undefined)}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
