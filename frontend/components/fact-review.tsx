"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowLeftRight,
  Check,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Pencil,
  Plus,
  RotateCcw,
  X,
} from "lucide-react";
import {
  corpusLink,
  go,
  message,
  params,
  post,
  stamp,
  useData,
} from "@/lib/api";
import {
  actor,
  coord,
  names,
  occurrences,
  pretty,
  roles,
  triple,
  type Board,
  type Detail,
  type Fact,
  type Role,
  type Scope,
  type Span,
  type Statement,
} from "@/lib/facts";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Feedback } from "./shared";

function Quotation({
  text,
  code,
  value,
}: {
  text: string;
  code: string;
  value: Statement;
}) {
  const chars = Array.from(text),
    spans = roles
      .map((k) => ({ ...value[k], k }))
      .filter(
        (s) =>
          s.unit === code &&
          s.start !== null &&
          s.end !== null &&
          chars.slice(s.start, s.end).join("") === s.text,
      );
  const offsets = Array.from(
    new Set([0, chars.length, ...spans.flatMap((s) => [s.start!, s.end!])]),
  ).sort((a, b) => a - b);
  return (
    <p>
      {offsets.slice(1).map((end, i) => {
        const start = offsets[i],
          s = spans.find((x) => x.start! <= start && x.end! >= end);
        const part = chars.slice(start, end).join("");
        return s ? (
          <mark
            className={"fact-" + s.k}
            key={start}
            title={names[s.k] + " " + coord(s)}
          >
            {part}
          </mark>
        ) : (
          part
        );
      })}
    </p>
  );
}

function SpanEditor({
  label,
  span,
  quotes,
  onChange,
  remove,
}: {
  label: string;
  span: Span;
  quotes: Detail["quotes"];
  onChange: (s: Span) => void;
  remove?: () => void;
}) {
  const matches = occurrences(
    span.unit,
    quotes[span.unit]?.text || "",
    span.text,
  );
  function update(unit: string, text: string) {
    const found = occurrences(unit, quotes[unit]?.text || "", text);
    onChange(
      found.length === 1 ? found[0] : { unit, text, start: null, end: null },
    );
  }
  return (
    <div className="fact-span">
      <span>{label}</span>
      <select
        aria-label={label + "单元"}
        value={span.unit}
        onChange={(e) => update(e.target.value, span.text)}
      >
        {Object.keys(quotes).map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      <Input
        aria-label={label + "原文"}
        value={span.text}
        placeholder="输入原文片段"
        onChange={(e) => update(span.unit, e.target.value)}
      />
      <select
        aria-label={label + "位置"}
        value={span.start ?? ""}
        onChange={(e) => {
          const result = matches.find(
            (m) => String(m.start) === e.target.value,
          );
          if (result) onChange(result);
        }}
      >
        <option value="" disabled>
          {matches.length ? "选择位置" : "未匹配"}
        </option>
        {matches.map((m) => (
          <option value={m.start!} key={m.start}>
            [{m.start}, {m.end})
          </option>
        ))}
      </select>
      {remove && (
        <button aria-label={"删除" + label} onClick={remove}>
          <X size={15} />
        </button>
      )}
    </div>
  );
}

function Editor({
  fact,
  value,
  change,
}: {
  fact: Detail;
  value: Statement;
  change: (v: Statement) => void;
}) {
  return (
    <div className="fact-edit">
      <div className="fact-line">
        <strong>修订原文陈述</strong>
        <Button
          size="xs"
          variant="outline"
          onClick={() =>
            change({ ...value, subject: value.object, object: value.subject })
          }
        >
          <ArrowLeftRight />
          交换主宾
        </Button>
        <small>同词多次出现时请选择字符区间，起点从 0 计。</small>
      </div>
      {roles.map((k) => (
        <SpanEditor
          key={k}
          label={names[k]}
          span={value[k]}
          quotes={fact.quotes}
          onChange={(s) => change({ ...value, [k]: s })}
        />
      ))}
      {(["qualifiers", "conditions"] as const).map((k) => (
        <div key={k}>
          {value[k].map((span, i) => (
            <SpanEditor
              key={i}
              label={names[k] + (i + 1)}
              span={span}
              quotes={fact.quotes}
              onChange={(s) =>
                change({
                  ...value,
                  [k]: value[k].map((v, j) => (j === i ? s : v)),
                })
              }
              remove={() =>
                change({ ...value, [k]: value[k].filter((_, j) => j !== i) })
              }
            />
          ))}
        </div>
      ))}
      <div className="fact-line">
        <select
          aria-label="极性"
          value={value.polarity}
          onChange={(e) => change({ ...value, polarity: e.target.value })}
        >
          {["肯定", "否定"].map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
        <select
          aria-label="语气"
          value={value.modality}
          onChange={(e) => change({ ...value, modality: e.target.value })}
        >
          {["陈述", "表格陈述", "计划", "条件", "推测", "观察", "测量"].map(
            (v) => (
              <option key={v}>{v}</option>
            ),
          )}
        </select>
        {(["qualifiers", "conditions"] as const).map((k) => (
          <Button
            size="xs"
            variant="outline"
            key={k}
            onClick={() =>
              change({
                ...value,
                [k]: [
                  ...value[k],
                  { unit: fact.unit, start: null, end: null, text: "" },
                ],
              })
            }
          >
            <Plus />
            {names[k]}
          </Button>
        ))}
      </div>
    </div>
  );
}

function Summary({ value }: { value: Statement }) {
  return (
    <div className="fact-summary">
      <p>
        {triple(value)}　{value.polarity} · {value.modality}
      </p>
      <small>{roles.map((k) => coord(value[k])).join("　")}</small>
      {(["qualifiers", "conditions"] as const).map(
        (k) =>
          value[k].length > 0 && (
            <p key={k}>
              {names[k]}　
              {value[k].map((s) => s.text + " " + coord(s)).join("、")}
            </p>
          ),
      )}
    </div>
  );
}

function History({ fact, scope }: { fact: Detail; scope: Scope }) {
  return (
    <div className="fact-history">
      <details open={fact.history.length > 0 || fact.annotations.length > 0}>
        <summary>
          审核历史 {fact.history.length}　归组与标注 {fact.annotations.length}
        </summary>
        {fact.history.map((h) => (
          <div key={h.revision}>
            <strong>
              #{h.revision}　
              {h.action === "unreviewed" ? "重新打开" : pretty(h.action)}
            </strong>
            　{actor(scope.catalog, h.actor)}　{stamp(h.created)}
            <p>{h.note}</p>
            <Summary value={h.snapshot} />
          </div>
        ))}
        {fact.annotations.map((h) => (
          <div key={h.evidence + h.revision}>
            <strong>
              {h.group_name || "自动归组"} · {pretty(h.role)}
            </strong>
            　{actor(scope.catalog, h.actor)}　{stamp(h.created)}
            <p>{h.note}</p>
          </div>
        ))}
        <div>
          <strong>原始抽取</strong>
          <Summary value={fact.original} />
        </div>
      </details>
      <details>
        <summary>任务快照与来源</summary>
        <p>
          {fact.name} · {fact.corpus_version} · 版本 {fact.number} ·{" "}
          {fact.asset}
        </p>
        <p>
          {fact.task} · {fact.ref} · 词库 {fact.library} {fact.version} ·
          类型修订 {fact.class_revision ?? "未知"} · 本体版本{" "}
          {fact.ontology_version ?? "未知"}
        </p>
        <p>SHA-256　{fact.digest}</p>
        {fact.imported && (
          <p>
            导入人 {actor(scope.catalog, fact.imported.actor)} ·{" "}
            {stamp(fact.imported.created)} · {fact.imported.metadata.version} ·{" "}
            {fact.imported.metadata.qwen_model} · 结果摘要{" "}
            {fact.imported.metadata.results_sha256}
          </p>
        )}
        <pre>{JSON.stringify(fact.raw, null, 2)}</pre>
      </details>
    </div>
  );
}

function ReviewForm({
  fact,
  scope,
  next,
}: {
  fact: Detail;
  scope: Scope;
  next: () => void;
}) {
  const [edit, setEdit] = useState(false),
    [value, change] = useState(fact.statement),
    [note, setNote] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const open = fact.status === "unreviewed";
  const missing = roles.some(
    (k) =>
      value[k].start === null &&
      !(k === "predicate" && fact.kind === "structure"),
  );
  const disabled = busy || !scope.expert;
  async function submit(action: string) {
    if (action !== "confirmed" && !note.trim()) {
      setError("请填写本次审核说明");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await post(scope.root + "/facts/" + fact.id + "/review", {
        expert: scope.expert,
        task: fact.task,
        revision: fact.revision,
        action,
        note,
        ...(action === "corrected" ? { statement: value } : {}),
      });
      scope.notify(
        action === "reopen" ? "已重新打开，等待审核" : "审核意见已保存",
      );
      scope.refresh();
      if (action !== "reopen") next();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }
  return (
    <>
      <div className="fact-line">
        <span className="fact-tag" data-state={fact.status}>
          {pretty(fact.status)}
        </span>
        <strong>{pretty(fact.source)}</strong>
        <span>
          {pretty(fact.method)} · {pretty(fact.kind)}
        </span>
        <span>
          {pretty(fact.mapping)} {fact.ontology_name}
        </span>
        <button
          className="text-link"
          onClick={() => go("graph-task", fact.task)}
        >
          {fact.task} 原图
        </button>
      </div>
      <div className="fact-triple">
        {roles.map((k: Role) => (
          <div key={k}>
            <small>
              {names[k]}　{coord(value[k])}
            </small>
            <strong className={"fact-" + k}>{value[k].text || "待补齐"}</strong>
            {!edit && (
              <small>
                {k === "predicate"
                  ? fact.label !== value[k].text
                    ? "抽取标签 · " + fact.label
                    : pretty(fact.kind)
                  : fact.entities[k].type}
              </small>
            )}
          </div>
        ))}
      </div>
      <div className="fact-line">
        <b>
          {value.polarity} · {value.modality}
        </b>
        {value.qualifiers.map((s, i) => (
          <span title={coord(s)} key={i}>
            限定「{s.text}」
          </span>
        ))}
        {value.conditions.map((s, i) => (
          <span title={coord(s)} key={i}>
            条件「{s.text}」
          </span>
        ))}
      </div>
      {fact.reason && <p className="fact-warning">{fact.reason}</p>}
      {fact.kind === "structure" && (
        <p className="fact-warning">
          谓词由表格结构归纳，不计入原文表达和支持位置。
        </p>
      )}
      {fact.source === "p1" && (
        <p className="fact-warning">
          模型建议优先复核，仍须核对原文及适用范围。
        </p>
      )}
      <div className="fact-quotes">
        {Object.values(fact.quotes).map((q) => (
          <div key={q.code}>
            <div className="fact-line">
              <strong>{q.code}</strong>
              <small>{q.location}</small>
              {q.historical && (
                <small className="fact-warning">
                  历史任务快照，坐标与语料索引不同
                </small>
              )}
              {fact.corpus_version && !q.historical && (
                <a
                  href={corpusLink(scope.domain, fact.corpus_version, q.code)}
                  target="_blank"
                  rel="noreferrer"
                >
                  查看原文 <ExternalLink size={12} />
                </a>
              )}
            </div>
            <Quotation text={q.text} code={q.code} value={value} />
          </div>
        ))}
      </div>
      {edit && <Editor fact={fact} value={value} change={change} />}
      {open && missing && (
        <p className="fact-warning">缺少已定位的主谓宾，须先修订才能确认。</p>
      )}
      <textarea
        aria-label="审核说明"
        maxLength={1000}
        rows={2}
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder={
          open ? "审核说明（修订、驳回时必填）" : "如需重新审核，请填写原因"
        }
      />
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="fact-line">
        {!open ? (
          <Button
            size="sm"
            variant="outline"
            disabled={disabled}
            onClick={() => submit("reopen")}
          >
            <RotateCcw />
            重新打开
          </Button>
        ) : edit ? (
          <>
            <Button
              size="sm"
              disabled={disabled || missing}
              onClick={() => submit("corrected")}
            >
              <Check />
              保存修订并确认
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => {
                setEdit(false);
                change(fact.statement);
                setError("");
              }}
            >
              取消修订
            </Button>
          </>
        ) : (
          <>
            <Button
              size="sm"
              disabled={disabled || missing}
              onClick={() => submit("confirmed")}
            >
              <Check />
              确认事实
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={disabled}
              onClick={() => setEdit(true)}
            >
              <Pencil />
              修订
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="fact-reject"
              disabled={disabled}
              onClick={() => submit("rejected")}
            >
              <X />
              驳回
            </Button>
          </>
        )}
        <small>只保存审核记录，原图和本体保持不变。</small>
      </div>
      <History fact={fact} scope={scope} />
    </>
  );
}

export function ReviewDetail({
  row,
  scope,
  next,
}: {
  row: Fact;
  scope: Scope;
  next: () => void;
}) {
  const { data, error } = useData<Detail>(
    scope.root + "/facts/" + row.id + "?" + params({ task: row.task }),
    scope.revision,
  );
  if (!data) return <Feedback error={error} />;
  return (
    <ReviewForm
      key={row.id + ":" + data.revision}
      fact={data}
      scope={scope}
      next={next}
    />
  );
}

export function ReviewList({
  board,
  scope,
  initial,
}: {
  board: Board;
  scope: Scope;
  initial: string;
}) {
  const selected = initial,
    setSelected = scope.focusFact;
  const rows = board.items;
  const index = Math.max(
    0,
    rows.findIndex((r) => r.id === selected || r.ref === selected),
  );
  const fact = rows[index],
    focus = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    focus.current?.scrollIntoView({ block: "nearest" });
  }, [fact.id]);
  function next() {
    const row = [...rows.slice(index + 1), ...rows.slice(0, index)].find(
      (r) => r.status === "unreviewed",
    );
    if (row) setSelected(row.id);
  }
  return (
    <div className="fact-split">
      <section className="fact-list">
        <div className="fact-bar">
          <strong>审核队列</strong>
          <small>
            待审核 {board.stats.statuses.unreviewed || 0} / {rows.length}
          </small>
        </div>
        <div className="fact-scroll">
          {rows.map((r) => (
            <button
              key={r.id}
              ref={r === fact ? focus : null}
              className="fact-row"
              aria-pressed={r === fact}
              onClick={() => setSelected(r.id)}
            >
              <div className="fact-line">
                <b>
                  {r.task} · {r.unit}
                </b>
                <small>
                  {pretty(r.source)} · {pretty(r.method)}
                </small>
                <span className="fact-tag" data-state={r.status}>
                  {pretty(r.status)}
                </span>
              </div>
              <div className="fact-snippet">
                {r.statement.subject.text || "缺主语"}{" "}
                <strong>{r.statement.predicate.text || "缺谓词"}</strong>{" "}
                {r.statement.object.text || "缺宾语"}
              </div>
              {(r.statement.modality !== "陈述" ||
                r.statement.polarity !== "肯定") && (
                <small>
                  {r.statement.polarity} · {r.statement.modality}
                </small>
              )}
            </button>
          ))}
        </div>
      </section>
      <section className="fact-main">
        <div className="fact-bar">
          <strong>原文核对</strong>
          <div className="fact-line">
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="上一条事实"
              disabled={!index}
              onClick={() => setSelected(rows[index - 1].id)}
            >
              <ChevronLeft />
            </Button>
            <small>
              {index + 1} / {rows.length}
            </small>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="下一条事实"
              disabled={index + 1 === rows.length}
              onClick={() => setSelected(rows[index + 1].id)}
            >
              <ChevronRight />
            </Button>
          </div>
        </div>
        <div className="fact-scroll fact-pad" key={fact.id}>
          <ReviewDetail row={fact} scope={scope} next={next} />
        </div>
      </section>
    </div>
  );
}
