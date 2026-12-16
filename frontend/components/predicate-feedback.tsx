"use client";

import { useState } from "react";
import { BookOpenCheck } from "lucide-react";
import {
  message,
  post,
  stamp,
  useData,
  type Catalog,
  type Graph,
  type Named,
  type Relation,
} from "@/lib/api";
import { Button } from "./ui/button";
import { Dialog, DialogTitle, DialogTrigger, DialogContent } from "./ui/dialog";
import { Feedback } from "./shared";

type Predicate = Named & {
  subject_type: string;
  object_type: string;
  expressions: string[];
};
export type Entry = {
  id: string;
  task: string;
  relation: string;
  status: "pending" | "approved" | "published" | "rejected";
  proposal: Named & {
    subject_type: string;
    object_type: string;
    raw: string;
    definition?: string;
    target: string;
    note: string;
    document: string;
    unit: string;
    subject: string;
    object: string;
    polarity: string;
    modality: string;
  };
  reviewer: string | null;
  publisher: string | null;
  review_note: string;
  returned_by?: string;
  return_note?: string;
  created: string;
  version: number | null;
};
type Library = {
  version: number;
  predicates: Predicate[];
  feedback: Entry[];
  types: Named[];
};
type Props = {
  domain: string;
  task: string;
  relation: Relation;
  triple: string;
};
export const statuses = {
  pending: "待审核",
  approved: "待发布",
  published: "已发布",
  rejected: "已驳回",
};

export default function PredicateFeedback(props: Props) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button className="predicate-trigger">
          <BookOpenCheck size={14} />
          本体反馈
        </button>
      </DialogTrigger>
      <DialogContent className="predicate-dialog" aria-describedby={undefined}>
        <DialogTitle>本体谓词反馈</DialogTitle>
        <Panel {...props} />
      </DialogContent>
    </Dialog>
  );
}

export function Evidence({
  entry,
}: {
  entry: Pick<Entry, "relation" | "task">;
}) {
  const [document, id] = entry.relation.split("/");
  const { data, error } = useData<{ evidence: Graph["evidence"][string][] }>(
    "/tasks/" +
      encodeURIComponent(entry.task) +
      "/relations/" +
      encodeURIComponent(document) +
      "/" +
      encodeURIComponent(id),
  );
  if (!data) return <Feedback error={error} />;
  return (
    <div className="predicate-sources">
      {data.evidence.map((e) => (
        <p key={e.unit}>
          <code>{e.unit}</code> {e.text}
        </p>
      ))}
    </div>
  );
}

function Panel({ domain, task, relation, triple }: Props) {
  const [tab, show] = useState<"new" | "review" | "catalogue">("new");
  const [revision, refresh] = useState(0);
  const [target, choose] = useState("");
  const [selected, select] = useState("");
  const [error, fail] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, tell] = useState("");
  const root = "/domains/" + encodeURIComponent(domain);
  const result = useData<Library>(root + "/predicates", revision);
  const team = useData<Catalog>("/catalog");
  const data = result.data;
  if (!data || !team.data)
    return <Feedback error={result.error || team.error} />;
  const experts = team.data.members.filter((m) =>
    ["领域专家", "专家"].includes(m.role),
  );
  const person = (id: string | null) =>
    experts.find((e) => e.id === id)?.name || id;
  const type = (id: string) =>
    id ? data.types.find((t) => t.id === id)?.name || id : "不限类型";
  const open = data.feedback.find(
    (e) =>
      e.task === task &&
      e.relation === relation.id &&
      ["pending", "approved"].includes(e.status),
  );
  const active =
    data.feedback.find((e) => e.id === selected) || open || data.feedback[0];
  const p = active?.proposal;
  async function act(path: string, body: object, success: string) {
    fail("");
    tell("");
    setBusy(true);
    try {
      const response = await post<{ id?: string }>(path, body);
      if (response.id) select(response.id);
      tell(success);
      show("review");
      refresh((n) => n + 1);
    } catch (e) {
      fail(message(e));
      refresh((n) => n + 1);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <nav className="predicate-tabs">
        <button aria-pressed={tab === "new"} onClick={() => show("new")}>
          当前关系
        </button>
        <button aria-pressed={tab === "review"} onClick={() => show("review")}>
          审核与发布 · {data.feedback.length}
        </button>
        <button
          aria-pressed={tab === "catalogue"}
          onClick={() => show("catalogue")}
        >
          已发布谓词 · {data.predicates.length}
        </button>
      </nav>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="predicate-success">
          {notice}
        </p>
      )}
      {tab === "new" && (
        <>
          <div className="predicate-source">
            <strong>{triple}</strong>
            <p>
              原始谓词「{relation.raw_predicate}」 · {task}
            </p>
            <Evidence entry={{ task, relation: relation.id }} />
          </div>
          <p>仅在这个表达可复用时提出建议。提交反馈不会改动本次抽取结果。</p>
          {open ? (
            <Button
              variant="outline"
              onClick={() => {
                select(open.id);
                show("review");
              }}
            >
              查看已提交的反馈
            </Button>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const fields = Object.fromEntries(
                  new FormData(e.currentTarget),
                );
                void act(
                  "/tasks/" + encodeURIComponent(task) + "/predicate-feedback",
                  { relation: relation.id, ...fields },
                  "已提交，等待领域专家审核。",
                );
              }}
            >
              <label>
                反馈方式
                <select
                  name="target"
                  value={target}
                  onChange={(e) => choose(e.target.value)}
                >
                  <option value="">建议新增谓词</option>
                  {data.predicates.map((v) => (
                    <option key={v.id} value={v.id}>
                      补充表达至「{v.name}」
                    </option>
                  ))}
                </select>
              </label>
              {!target && (
                <>
                  <label>
                    规范谓词
                    <input
                      name="name"
                      required
                      maxLength={80}
                      defaultValue={relation.predicate}
                    />
                  </label>
                  <label>
                    谓词定义
                    <textarea
                      name="definition"
                      required
                      maxLength={1500}
                      rows={2}
                    />
                  </label>
                  <div className="predicate-types">
                    {["主语类型", "宾语类型"].map((title, i) => (
                      <label key={title}>
                        {title}
                        <select name={i === 0 ? "subject_type" : "object_type"}>
                          <option value="">不限类型</option>
                          {data.types.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    ))}
                  </div>
                  <small>
                    不限类型时，发布的表达可匹配本领域的其他主语和宾语。若含义取决于上下文，请先核对适用范围。
                  </small>
                </>
              )}
              <label>
                适用范围与理由
                <textarea name="note" rows={2} maxLength={1000} />
              </label>
              <Button type="submit" disabled={busy}>
                提交反馈
              </Button>
            </form>
          )}
        </>
      )}
      {tab === "review" &&
        (!active ? (
          <p>当前领域暂无反馈。</p>
        ) : (
          <>
            <label>
              本领域反馈
              <select
                value={active.id}
                onChange={(e) => {
                  select(e.target.value);
                  tell("");
                  fail("");
                }}
              >
                {data.feedback.map((e) => (
                  <option key={e.id} value={e.id}>
                    {statuses[e.status]} · {e.task} · {e.proposal.raw} →{" "}
                    {e.proposal.name} · {e.proposal.unit}
                  </option>
                ))}
              </select>
            </label>
            <div className="predicate-source">
              <strong>
                {p.target ? "补充表达" : "新增谓词"} · {p.name}
              </strong>
              {p.definition && <p>{p.definition}</p>}
              <p>
                {type(p.subject_type)} → {type(p.object_type)}　{p.note}
              </p>
              <p>
                {p.subject} — {p.raw} → {p.object}　{p.polarity} · {p.modality}
              </p>
              <p>
                {p.document} · {stamp(active.created)}
              </p>
              <Evidence entry={active} />
            </div>
            {active.reviewer && (
              <p>
                审核人 {person(active.reviewer)}　{active.review_note}
              </p>
            )}
            {active.status === "published" && (
              <p>
                发布人 {person(active.publisher)} · 版本 {active.version}
              </p>
            )}
            {active.returned_by && (
              <p>
                退回人 {person(active.returned_by)}　{active.return_note}
              </p>
            )}
            {["pending", "approved"].includes(active.status) && (
              <form
                key={active.id + active.status}
                onSubmit={(e) => {
                  e.preventDefault();
                  const fields = Object.fromEntries(
                    new FormData(e.currentTarget),
                  );
                  const action = (
                    e.nativeEvent as SubmitEvent
                  ).submitter?.getAttribute("value");
                  if (!action) return;
                  void act(
                    root + "/predicate-feedback/" + active.id,
                    { ...fields, action },
                    action === "approve"
                      ? "已审核通过，尚未发布。"
                      : action === "reject"
                        ? "已驳回。"
                        : "已发布，仅对后续启用映射的任务生效。",
                  );
                }}
              >
                <label>
                  领域专家
                  <select name="expert" required defaultValue="">
                    <option value="" disabled>
                      请选择领域专家
                    </option>
                    {experts.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                  </select>
                </label>
                {active.status === "pending" ? (
                  <>
                    <label>
                      审核说明
                      <input name="note" maxLength={1000} />
                    </label>
                    <div className="actions">
                      <Button type="submit" value="approve" disabled={busy}>
                        审核通过
                      </Button>
                      <Button
                        type="submit"
                        value="reject"
                        variant="outline"
                        disabled={busy}
                      >
                        驳回
                      </Button>
                    </div>
                  </>
                ) : (
                  <>
                    <p>
                      发布后，本领域新建的任务可引用此谓词。历史任务保持原版本。
                    </p>
                    <Button type="submit" value="publish" disabled={busy}>
                      发布到本领域
                    </Button>
                    <Button
                      type="submit"
                      value="reject"
                      variant="outline"
                      disabled={busy}
                    >
                      退回变更
                    </Button>
                  </>
                )}
              </form>
            )}
          </>
        ))}
      {tab === "catalogue" && (
        <>
          <p>
            {data.predicates.length
              ? "本领域当前版本 " + data.version
              : "本领域尚未发布谓词。开放抽取可独立运行。"}
          </p>
          {data.predicates.map((p) => (
            <div key={p.id} className="predicate-source">
              <strong>{p.name}</strong> · {type(p.subject_type)} →{" "}
              {type(p.object_type)}
              <p>匹配表达　{p.expressions.join("、")}</p>
            </div>
          ))}
        </>
      )}
    </>
  );
}
