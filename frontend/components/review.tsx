"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ClipboardCheck, Sparkles } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { CandidateEvidence } from "./tasks";
import {
  Actor,
  History,
  OwnershipInfo,
  statuses,
  TargetPicker,
  useChecked,
  type Members,
} from "./lifecycle";
import { CandidateBatch } from "./candidate-batch";
import { TypePicker } from "./type-picker";
import { AiReviewResult } from "./ai-review-result";
import {
  DefinitionField,
  matchingSuggestion,
  type DefinitionDraft,
} from "./definition-field";
import { Feedback, Pager, Panel, SearchBox, Status, usePages } from "./shared";
import {
  go,
  message,
  params,
  post,
  useData,
  type AiReview,
  type Candidate,
  type Candidates,
  type Notify,
} from "@/lib/api";

function Decision({
  lib,
  c,
  onSave,
  members,
  actor,
  setActor,
  refresh,
  runAi,
  aiBusy,
}: {
  lib: string;
  c: Candidate;
  onSave: () => void;
  actor: string;
  setActor: (v: string) => void;
  members: Members;
  refresh: () => void;
  runAi: () => void;
  aiBusy: boolean;
}) {
  const [action, setAction] = useState("new"),
    [name, setName] = useState(c.term),
    [type, setType] = useState(c.type_context.selected?.name || "领域术语"),
    [definition, define] = useState<DefinitionDraft>({
      text: c.term,
      isCandidateDefault: true,
    });
  const [target, choose] = useState(""),
    [formType, setFormType] = useState("同义词");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [note, setNote] = useState("");
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (aiBusy || busy) return;
    setBusy(true);
    setError("");
    try {
      await post("/libraries/" + lib + "/candidates/" + c.id + "/review", {
        action,
        revision: c.revision,
        actor,
        note,
        name,
        definition: definition.text,
        definition_suggestion:
          action === "new"
            ? matchingSuggestion(definition, name, type)?.id
            : undefined,
        semantic_type: type,
        concept_id: target,
        form_type: formType,
      });
      onSave();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel title="候选处理" meta={c.task} icon={<ClipboardCheck size={17} />}>
      <h2 className="lemma">{c.term}</h2>
      {c.status === "pending" && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={aiBusy || busy}
          onClick={runAi}
        >
          <Sparkles size={15} /> AI 审校此条
        </Button>
      )}
      <OwnershipInfo c={c} />
      <CandidateEvidence c={c} />
      <History c={c} />
      <form className="editor" onSubmit={save}>
        <fieldset>
          <legend>处理方式</legend>
          <div className="choices">
            {[
              ["new", "新增概念"],
              ["alias", "加入已有概念"],
              ["hold", "保留待核"],
              ["exclude", "排除"],
            ].map(([key, value]) => (
              <label key={key}>
                <input
                  type="radio"
                  checked={action === key}
                  onChange={() => setAction(key)}
                />
                {value}
              </label>
            ))}
          </div>
        </fieldset>
        {action === "new" && (
          <>
            <label>
              规范名
              <Input
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <TypePicker
              lib={lib}
              value={type}
              change={setType}
              candidate={c}
              disabled={busy || aiBusy}
              refresh={refresh}
            />
            <DefinitionField
              lib={lib}
              candidate={c.id}
              name={name}
              semanticType={type}
              draft={definition}
              change={define}
            />
          </>
        )}
        {action === "alias" && (
          <>
            <TargetPicker lib={lib} value={target} change={choose} />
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
          </>
        )}
        <Actor members={members} value={actor} change={setActor} />
        <label>
          处理说明
          <Input
            maxLength={1000}
            required={action === "hold" && c.status === "hold"}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder={
              action === "hold" && c.status === "hold"
                ? "请补充待核原因"
                : "选填"
            }
          />
        </label>
        {error && (
          <>
            <Feedback error={error} />
            <button type="button" className="text-link" onClick={refresh}>
              刷新候选
            </button>
          </>
        )}
        <Button disabled={busy || aiBusy} type="submit">
          {action === "hold"
            ? "保留待核"
            : action === "exclude"
              ? "排除候选"
              : "收录至草稿"}
        </Button>
      </form>
    </Panel>
  );
}
export function ReviewView({
  lib,
  initial,
  members,
  task,
  revision,
  refresh,
  notify,
}: {
  lib: string;
  task: string;
  initial: string;
  members: Members;
  revision: number;
  refresh: () => void;
  notify: Notify;
}) {
  const pages = usePages(),
    [q, setQ] = useState(""),
    [status, setStatus] = useState(initial ? "" : "pending"),
    [focus, setFocus] = useState(initial),
    [concept, filterConcept] = useState(""),
    [actor, setActor] = useState("本地审校人"),
    [batch, openBatch] = useState<Candidate[]>(),
    [resume, setResume] = useState<{
      status: string;
      concept: string;
      page: number;
      next: string;
    }>(),
    [selection, select] = useState("");
  const checked = useChecked<Candidate>();
  function reset() {
    pages.reset();
    select("");
    checked.clear();
    setFocus("");
    setResume(undefined);
    filterConcept("");
  }
  function reload() {
    checked.clear();
    refresh();
  }
  const { data, error } = useData<Candidates>(
    "/libraries/" +
      lib +
      "/candidates?" +
      params({
        task: concept || resume?.concept ? "" : task,
        q,
        status,
        candidate: focus,
        concept,
        page: pages.page,
        page_size: pages.size,
      }),
    revision,
  );
  const current = data?.items.find((c) => c.id === selection) || data?.items[0];
  const active = useRef<AbortController | null>(null);
  const [progress, setProgress] = useState("");
  const [aiError, setAiError] = useState("");
  const [results, setResults] = useState<
    { id: string; term: string; report: AiReview }[]
  >([]);
  useEffect(() => () => active.current?.abort(), []);

  async function reviewWithAi(items: Candidate[]) {
    if (active.current || !items.length) return;
    const controller = new AbortController();
    active.current = controller;
    setResults([]);
    setAiError("");
    let term = "";
    try {
      for (const [index, candidate] of items.entries()) {
        term = candidate.term;
        setProgress(
          "正在审校 " + (index + 1) + "/" + items.length + " · " + term,
        );
        const result = await post<{ ai_review: AiReview }>(
          "/libraries/" +
            lib +
            "/candidates/" +
            candidate.id +
            "/ai-review?" +
            params({ task, revision: candidate.revision }),
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setResults((previous) => [
          ...previous,
          { id: candidate.id, term: candidate.term, report: result.ai_review },
        ]);
      }
    } catch (e) {
      if (!controller.signal.aborted)
        setAiError("「" + term + "」" + message(e));
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setProgress("");
        reload();
      }
    }
  }
  return (
    <div className="split compact review-split">
      <section className="list-pane" aria-label="候选审校列表">
        <div className="heading">
          {task ? (
            <button className="back" onClick={() => go("task", task)}>
              <ArrowLeft size={14} />
              返回任务 {task}
            </button>
          ) : (
            <h2>候选审校</h2>
          )}
          {status === "pending" &&
            !!data?.items.length &&
            !checked.rows.length && (
              <Button
                variant="outline"
                size="sm"
                disabled={!!progress}
                onClick={() => reviewWithAi(data.items)}
              >
                <Sparkles size={15} /> AI 审校本页（{data.items.length}）
              </Button>
            )}
        </div>
        <div className="toolbar">
          <SearchBox
            hint="搜索候选写法"
            value={q}
            onChange={(v) => {
              setQ(v);
              pages.reset();
              select("");
              checked.clear();
              setFocus("");
              setResume(undefined);
            }}
          />
          <select
            value={status}
            aria-label="审校队列"
            onChange={(e) => {
              setStatus(e.target.value);
              reset();
            }}
          >
            <option value="">全部候选</option>
            {Object.entries(statuses).map(([s, label]) => (
              <option key={s} value={s}>
                {label}
                {data ? " · " + (data.counts[s] || 0) : ""}
              </option>
            ))}
          </select>
        </div>
        {(focus || concept) && (
          <div className="filter-note">
            <span>
              {focus ? "已定位到一处原文" : "全库关联概念 · " + concept}
            </span>
            {resume && (
              <button
                className="text-link"
                onClick={() => {
                  reset();
                  setStatus(resume.status);
                  filterConcept(resume.concept);
                  pages.setPage(resume.page);
                  select(resume.next);
                }}
              >
                继续审校
              </button>
            )}
            <button
              className="text-link"
              onClick={() => {
                reset();
                setQ("");
              }}
            >
              清除定位
            </button>
          </div>
        )}
        {checked.rows.length > 0 ? (
          <div className="selection-bar">
            <b>已选 {checked.rows.length} 条</b>
            <button className="text-link" onClick={checked.clear}>
              清空
            </button>
            <div className="actions">
              {checked.rows.every((c) => c.status === "pending") && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!!progress}
                  onClick={() => reviewWithAi(checked.rows)}
                >
                  <Sparkles size={14} />
                  AI 审校所选
                </Button>
              )}
              <Button
                size="sm"
                disabled={!!progress}
                onClick={() => openBatch(checked.rows)}
              >
                批量处理
              </Button>
            </div>
          </div>
        ) : (
          status === "pending" && (
            <p className="muted review-hint">
              勾选可跨页处理。AI 收录写入草稿，归属不确定时转入待核。
            </p>
          )
        )}
        {!data ? (
          <Feedback error={error} />
        ) : (
          <>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th className="pick-col">
                      <input
                        type="checkbox"
                        aria-label="全选本页候选"
                        disabled={!!progress || !data.items.length}
                        checked={
                          !!data.items.length &&
                          data.items.every((c) => checked.has(c.id))
                        }
                        onChange={(e) =>
                          checked.toggle(data.items, e.target.checked)
                        }
                      />
                    </th>
                    <th>候选写法</th>
                    <th>类型 / 归属</th>
                    <th className="task-col">来源任务</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((c) => (
                    <tr
                      key={c.id}
                      data-selected={current?.id === c.id}
                      onClick={() => select(c.id)}
                    >
                      <td
                        className="pick-col"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <input
                          type="checkbox"
                          aria-label={
                            "选择 " + c.term + " " + c.code + " " + c.start
                          }
                          disabled={!!progress}
                          checked={checked.has(c.id)}
                          onChange={(e) =>
                            checked.toggle([c], e.target.checked)
                          }
                        />
                      </td>
                      <td>
                        <button
                          className="table-title"
                          onClick={() => select(c.id)}
                        >
                          {c.term}
                        </button>
                        <small>
                          {c.code} · {c.location}
                        </small>
                      </td>
                      <td>
                        {c.type_context.selected?.name ||
                          (c.type_context.ambiguous ? "多项建议" : "未确定")}
                        <small>{c.target?.name || c.language}</small>
                      </td>
                      <td className="task-col">
                        <button
                          className="text-link"
                          onClick={() => go("task", c.task)}
                        >
                          {c.task}
                        </button>
                      </td>
                      <td>
                        <Status value={c.status} />
                        {c.correction && (
                          <small className="correction-label">有更正草稿</small>
                        )}
                        {c.last_event?.source === "ai" && (
                          <small>AI 审校</small>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!data.total && <Feedback text="当前队列没有匹配的候选。" />}
            <Pager data={data} pages={pages} label="候选审校分页" />
          </>
        )}
        {(progress || aiError || !!results.length) && (
          <section className="ai-review-log" aria-label="本次 AI 审校结果">
            {progress && <Feedback text={progress} />}
            {aiError && <Feedback error={aiError} />}
            {!!results.length && (
              <h4>本次 AI 审校 · 已处理 {results.length} 条</h4>
            )}
            {results.map((r) => (
              <AiReviewResult key={r.id} term={r.term} result={r.report} />
            ))}
          </section>
        )}
      </section>
      {current &&
        (current.status === "pending" || current.status === "hold" ? (
          <Decision
            key={current.id + ":" + current.revision}
            lib={lib}
            actor={actor}
            setActor={setActor}
            members={members}
            c={current}
            refresh={refresh}
            aiBusy={!!progress}
            runAi={() => reviewWithAi([current])}
            onSave={() => {
              const index =
                data?.items.findIndex((c) => c.id === current.id) ?? 0;
              const next =
                data?.items[index + 1] ||
                data?.items.find((c) => c.id !== current.id);
              select(next?.id || "");
              reload();
              notify("已保存审校结果");
            }}
          />
        ) : (
          <Panel key={current.id} title="候选详情" meta={current.task}>
            <div className="decision-heading">
              <h2 className="lemma">{current.term}</h2>
              <Button
                size="sm"
                disabled={!!progress}
                onClick={() => openBatch([current])}
              >
                {current.status === "excluded"
                  ? "恢复审校"
                  : current.correction
                    ? "调整或取消更正"
                    : "纠正归属"}
              </Button>
            </div>
            <OwnershipInfo
              c={current}
              related={(id) => {
                reset();
                setStatus("");
                setQ("");
                filterConcept(id);
              }}
            />
            <History c={current} />
            <CandidateEvidence c={current} />
          </Panel>
        ))}
      {batch && (
        <CandidateBatch
          lib={lib}
          members={members}
          rows={batch}
          close={() => openBatch(undefined)}
          reload={reload}
          done={() => {
            const one = batch.length === 1 ? batch[0] : null;
            if (one) {
              select(one.id);
              if (["draft", "published", "excluded"].includes(one.status)) {
                if (!focus && data) {
                  const index = data.items.findIndex((c) => c.id === one.id);
                  const next = data.items[index + 1];
                  setResume({
                    status,
                    concept,
                    page:
                      data.page +
                      (!next && data.page * pages.size < data.total ? 1 : 0),
                    next: next?.id || "",
                  });
                }
                setFocus(one.id);
                filterConcept("");
                setStatus("");
                pages.reset();
              }
            }
            notify(
              "已保存 " +
                batch.length +
                " 条审校结果" +
                (batch.some((c) => c.status === "published")
                  ? "，公开版本保持不变"
                  : ""),
            );
            openBatch(undefined);
            reload();
          }}
        />
      )}
    </div>
  );
}
