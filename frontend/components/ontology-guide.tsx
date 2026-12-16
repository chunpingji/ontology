"use client";
import { useState } from "react";
import {
  ArrowRight,
  BookOpen,
  FileCheck2,
  Workflow,
  GitBranch,
  Play,
  Compass,
  CheckCircle2,
  ArrowUpRight,
} from "lucide-react";
import { go, useData, params } from "@/lib/api";
import {
  carry,
  exercise,
  linkedSets,
  previewScope,
  relevantChanges,
  type SetIndex,
} from "@/lib/ontology-map";
import type { Resources } from "@/lib/modeling";
import type { Board, Fact } from "@/lib/facts";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import { Button } from "./ui/button";
import { Feedback } from "./shared";
import "./ontology-map.css";

export function ChangeLinks({
  domain,
  ids,
  rows = [],
  suggestion,
  task,
  focus,
  info: provided,
}: {
  domain: string;
  ids: string[];
  rows?: Fact[];
  suggestion?: string;
  task?: string;
  focus?: string;
  info?: SetIndex;
}) {
  const request = useData<SetIndex>(
    provided ? null : "/domains/" + encodeURIComponent(domain) + "/change-sets",
  );
  const info = provided || request.data;
  if (!info)
    return request.error ? <p className="error">{request.error}</p> : null;
  const scope = previewScope(rows);
  const selected = relevantChanges(
    info.items,
    rows.filter((r) => r.task === scope.task),
    ids,
  );
  const related = linkedSets(info, Array.from(new Set([...ids, ...selected])));
  const canTry = info.tasks.length > 0 && selected.length > 0;
  if (!selected.length && !related.length && !suggestion) return null;
  return (
    <div className="atlas-carry">
      {canTry ? (
        <Button
          size="sm"
          variant="outline"
          onClick={() =>
            go(
              "ontology",
              domain,
              "sets",
              "",
              carry({
                ids: selected,
                task: scope.task || task,
                method: rows.length ? scope.method : "all",
                suggestion,
                focus,
              }),
            )
          }
        >
          <Play />
          带入变更集 · {selected.length} 项
        </Button>
      ) : (
        <small>
          {!info.tasks.length
            ? "完成图谱任务后可预览映射影响。"
            : "当前没有可带入的待审变更。"}
        </small>
      )}
      {canTry && selected.some((id) => !ids.includes(id)) && (
        <small>
          含{suggestion ? "建议证据" : "文档线索"}
          涉及的概念映射，可在预览前调整。
        </small>
      )}
      {related.map((s) => (
        <button
          type="button"
          className="text-link"
          key={s.id}
          onClick={() => go("ontology", domain, "sets", "", s.id)}
        >
          关联方案 · {s.name} ↗
        </button>
      ))}
    </div>
  );
}

export function EvidenceStart({
  domain,
  rows,
}: {
  domain: string;
  rows: Fact[];
}) {
  const root = "/domains/" + encodeURIComponent(domain);
  const { data } = useData<Resources>(root + "/modeling");
  const info = useData<SetIndex>(root + "/change-sets").data;
  if (!info || !data) return null;
  const example = exercise(data, info, rows);
  if (!example) return null;
  return (
    <button
      className="text-link"
      onClick={() =>
        go(
          "ontology",
          domain,
          "sets",
          "",
          carry({ ids: example.ids, ...example.scope, focus: example.verb.id }),
        )
      }
    >
      试算「{example.verb.name}」相关的 {example.ids.length} 项变更 ↗
    </button>
  );
}

const paths = [
  {
    id: "try",
    name: "先做一次预览",
    icon: Play,
    title: "看懂配置会改变哪些映射",
    steps: [
      ["从原文找关系", "找一组有原文谓词的图谱断言，查看主语和宾语。"],
      ["带入相关变更", "系统按原文表达和概念编号预选待审项，可以自行增减。"],
      [
        "点击“检查并预览”",
        "展开变化行查看类型依据，再点“图上对照”检查结构变化。练习无需保存或发布。",
      ],
    ],
  },
  {
    id: "classes",
    name: "建设类层级",
    icon: GitBranch,
    title: "建立可复用的类别和上下位关系",
    steps: [
      [
        "查询已有类",
        "先看本体类的定义和别名。判断下位类时，问“每个 X 都是一种 Y 吗？”",
      ],
      [
        "维护语义类型",
        "新增用“提出类型”，填写定义并选择生效的上位类型。已有类可直接编辑上位类型。",
      ],
      [
        "在本体图谱核对",
        "新增类通过审核后生效，编辑生效类保存即生效。类层级不经过变更集发布。",
      ],
    ],
  },
  {
    id: "suggest",
    name: "从证据建模",
    icon: Workflow,
    title: "让原文成为一项建模建议的依据",
    steps: [
      [
        "关系聚合",
        "打开任务，勾选同一含义的证据。“发起建模建议”在勾选后出现。",
      ],
      [
        "优先关联已有项",
        "先查匹配项。连接实体可选关系谓词，记录数值、日期等可选数据属性。填写依据并保存草稿。",
      ],
      [
        "提交核对并转交",
        "确认关联只补充证据。词库草稿、语义类型、属性和映射各自审核。",
      ],
    ],
  },
  {
    id: "fact",
    name: "只核对原文",
    icon: FileCheck2,
    title: "确认文档实际表达了什么",
    steps: [
      ["查看原句", "核对主谓宾方向、否定、计划和适用条件。"],
      [
        "作出判断",
        "选择确认事实、修订后确认或驳回。待核诊断确认后仍保留原来源。",
      ],
      [
        "查看证据统计",
        "回到关系聚合核对支持数和原文位置。到此可以结束，不会自动更新本体。",
      ],
    ],
  },
  {
    id: "publish",
    name: "审核与生效",
    icon: CheckCircle2,
    title: "让后续任务使用核准的语义配置",
    steps: [
      [
        "核对依据",
        "从审核项回查建模建议和原文，检查定义、角色方向、概念归属。",
      ],
      [
        "试算影响",
        "可预览谓词与映射的变化。数据属性请在所属类的拟议视图核对。",
      ],
      [
        "分别审核和发布",
        "专家逐项“审核通过”，再“发布到本领域”。新任务按开关使用发布配置，旧任务保持原样。",
      ],
    ],
  },
];
export function OntologyGuide({
  domain,
  initial = "try",
  task,
  compact = false,
}: {
  domain: string;
  initial?: string;
  task?: string;
  compact?: boolean;
}) {
  const [open, show] = useState(false),
    [key, pick] = useState(initial),
    [chosen, choose] = useState(task || "");
  const selected = paths.find((p) => p.id === key) || paths[0];
  const root = "/domains/" + encodeURIComponent(domain);
  const info = useData<SetIndex>(open ? root + "/change-sets" : null);
  const res = useData<Resources>(
    open && key === "try" ? root + "/modeling" : null,
  );
  const tasks = info.data?.tasks || [],
    current = tasks.find((t) => t.id === chosen) || tasks[0];
  const board = useData<Board>(
    open && key === "try" && current
      ? root + "/facts?" + params({ task: current.id, source: "graph" })
      : null,
  );
  const demo =
    info.data && res.data && board.data
      ? exercise(res.data, info.data, board.data.items)
      : null;
  function jump(view: string, ...parts: string[]) {
    show(false);
    go(view, domain, ...parts);
  }
  return (
    <Dialog open={open} onOpenChange={show}>
      <DialogTrigger asChild>
        <Button variant={compact ? "outline" : "default"} size="sm">
          <Compass />
          建设向导
        </Button>
      </DialogTrigger>
      <DialogContent className="atlas-guide" aria-describedby={undefined}>
        <DialogTitle>本体建设向导</DialogTitle>
        <div className="guide-choices">
          {paths.map((p) => (
            <button
              key={p.id}
              aria-pressed={key === p.id}
              onClick={() => pick(p.id)}
            >
              <p.icon size={16} />
              {p.name}
            </button>
          ))}
        </div>
        <div className="guide-instructions">
          <h2>{selected.title}</h2>
          <ol>
            {selected.steps.map(([action, help]) => (
              <li key={action}>
                <strong>{action}</strong>
                <p>{help}</p>
              </li>
            ))}
          </ol>
          {["try", "suggest", "fact"].includes(key) && !!current && (
            <label>
              参考任务
              <select
                aria-label="向导参考任务"
                value={current.id}
                onChange={(e) => choose(e.target.value)}
              >
                {tasks.map((t) => (
                  <option value={t.id} key={t.id}>
                    {t.id} · {t.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {key === "try" && (
            <div className="guide-example">
              {info.error || res.error || board.error ? (
                <Feedback error={info.error || res.error || board.error} />
              ) : !info.data || !res.data || (current && !board.data) ? (
                <Feedback />
              ) : demo ? (
                <>
                  <strong>
                    {demo.rows[0].statement.subject.text} →{" "}
                    {demo.rows[0].statement.predicate.text} →{" "}
                    {demo.rows[0].statement.object.text}
                  </strong>
                  <p>
                    匹配谓词「{demo.verb.name}」 ·{" "}
                    {demo.verb.mark === "live" ? "已发布" : "待处理"} · 预选{" "}
                    {demo.ids.length} 项
                  </p>
                  <small>
                    当前任务有 {demo.rows.length}{" "}
                    条同一表达的原图断言。表达相同仅作线索，请核对原文。
                  </small>
                </>
              ) : (
                <p>
                  {!current
                    ? "还没有完成的图谱任务，请先创建任务。"
                    : !info.data.items.length
                      ? "当前没有待审核或待发布的谓词和映射，可从原文发起建模建议。"
                      : "暂时没有可匹配的变更，可切换任务或手动选择。"}
                </p>
              )}
            </div>
          )}
        </div>
        <div className="guide-actions">
          {key === "try" && demo && (
            <>
              <Button
                variant="outline"
                onClick={() =>
                  jump("graph-groups", current.id, demo.rows[0].id)
                }
              >
                <BookOpen />
                看这组原文
              </Button>
              <Button
                onClick={() =>
                  jump(
                    "ontology",
                    "sets",
                    "",
                    carry({
                      ids: demo.ids,
                      ...demo.scope,
                      focus: demo.verb.id,
                    }),
                  )
                }
              >
                带入预览 <ArrowRight />
              </Button>
            </>
          )}
          {key === "try" &&
            !demo &&
            !!info.data &&
            (current ? (
              <Button
                onClick={() =>
                  info.data?.items.length
                    ? jump("ontology", "sets")
                    : jump("graph-groups", current.id)
                }
              >
                {" "}
                {info.data.items.length ? "手动选择变更" : "打开关系聚合"}{" "}
                <ArrowRight />
              </Button>
            ) : (
              <Button
                onClick={() => {
                  show(false);
                  go("graph");
                }}
              >
                打开图谱抽取 <ArrowRight />
              </Button>
            ))}
          {key === "classes" && (
            <>
              <Button
                variant="outline"
                onClick={() => jump("ontology", "classes")}
              >
                查看本体类
              </Button>
              <Button onClick={() => jump("types")}>
                维护语义类型 <ArrowRight />
              </Button>
            </>
          )}
          {key === "suggest" && (
            <>
              <Button
                variant="outline"
                onClick={() => jump("ontology", "suggestions")}
              >
                查看建模建议
              </Button>
              <Button onClick={() => jump("graph-groups", current?.id || "")}>
                选择证据 <ArrowRight />
              </Button>
            </>
          )}
          {key === "fact" && (
            <Button onClick={() => jump("graph-review", current?.id || "")}>
              打开事实审核 <ArrowRight />
            </Button>
          )}
          {key === "publish" && (
            <>
              <Button
                variant="outline"
                onClick={() => jump("ontology", "sets")}
              >
                先预览影响
              </Button>
              <Button onClick={() => jump("ontology", "review")}>
                查看审核队列 <ArrowUpRight />
              </Button>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
