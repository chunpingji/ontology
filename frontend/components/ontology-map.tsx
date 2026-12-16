"use client";
import dynamic from "next/dynamic";
import { useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpenCheck,
  ChevronRight,
  Focus,
  GitCompareArrows,
  Layers,
  Network,
  Search,
} from "lucide-react";
import { go, params, useData } from "@/lib/api";
import type { Board } from "@/lib/facts";
import {
  buildScene,
  classKey,
  classAttributes,
  carry,
  findItem,
  marks,
  normalizeText,
  sameVersions,
  titles,
  type Item,
  type Plan,
  type SetIndex,
  type SourceModel,
  type TypeEntry,
} from "@/lib/ontology-map";
import { neighbourhood } from "@/lib/ontology-layout";
import type { Resources, ResourceVersions } from "@/lib/modeling";
import { Button } from "./ui/button";
import { Feedback } from "./shared";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import { AtlasDetails, Progress } from "./ontology-details";
import "./ontology-map.css";

const Canvas = dynamic(() => import("./ontology-canvas"), {
  ssr: false,
  loading: () => <Feedback text="正在绘制本体图谱…" />,
});
type Props = {
  domain: string;
  model: SourceModel;
  initial?: string;
  plan?: Plan;
  versions?: ResourceVersions;
  revision?: number;
  reload?: () => void;
};
export function CompareMap({
  domain,
  model,
  plan,
  versions,
}: Required<Pick<Props, "domain" | "model" | "plan" | "versions">>) {
  const [open, show] = useState(false);
  return (
    <Dialog open={open} onOpenChange={show}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <GitCompareArrows />
          图上对照
        </Button>
      </DialogTrigger>
      <DialogContent className="atlas-modal" aria-describedby={undefined}>
        <DialogTitle>
          {plan.task} · 对照本次预览的 {plan.items.length} 项变更
        </DialogTitle>
        {open && (
          <OntologyMap
            domain={domain}
            model={model}
            plan={plan}
            versions={versions}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
export function OntologyMap(props: Props) {
  const { domain, model, plan, versions, revision } = props;
  const root = "/domains/" + encodeURIComponent(domain);
  const res = useData<Resources>(root + "/modeling", revision);
  const info = useData<SetIndex>(root + "/change-sets", revision);
  const types = useData<{ items: TypeEntry[] }>(root + "/types", revision);
  if (!info.data || !res.data || !types.data)
    return (
      <Feedback
        error={info.error || res.error || types.error}
        text="正在读取本体配置…"
      />
    );
  const snapshot = res.data.versions;
  const mismatch = [info.data.versions, versions].some(
    (v) => v && !sameVersions(v, snapshot),
  );
  if (
    mismatch ||
    model.version !== snapshot.version ||
    model.class_revision !== snapshot.classes ||
    plan?.items.some((id) => !info.data!.items.some((c) => c.id === id))
  ) {
    return (
      <div className="atlas-message">
        配置或待审范围已经变化，
        {plan ? "请刷新并重新预览后再对照。" : "请刷新后重试。"}
        {props.reload && (
          <Button variant="outline" size="sm" onClick={props.reload}>
            刷新图谱
          </Button>
        )}
      </div>
    );
  }
  return (
    <Atlas
      {...props}
      res={res.data}
      info={info.data}
      types={types.data.items}
    />
  );
}

function Atlas({
  domain,
  model,
  res,
  info,
  types,
  initial = "",
  plan,
  revision,
}: Props & { res: Resources; info: SetIndex; types: TypeEntry[] }) {
  const proposals = useMemo(
    () => info.items.filter((c) => !plan || plan.items.includes(c.id)),
    [info.items, plan],
  );
  const attributes = plan ? [] : model.attributeChanges;
  const countChanges = attributes.length + proposals.length;
  const attrFocus = model.history.find(
    (h) =>
      h.id === initial &&
      h.proposal.kind === "data_property" &&
      h.status !== "rejected",
  );
  const focusedClass =
    attrFocus?.status === "published"
      ? model.data_properties.find((p) => p.id === attrFocus.proposal.id)
          ?.class_id
      : attrFocus?.proposal.class_id;
  const [proposed, compare] = useState(
    !!plan ||
      initial === "draft" ||
      proposals.some((c) => c.id === initial) ||
      attributes.some((c) => c.id === initial),
  );
  const [includeTypes, toggleTypes] = useState(!countChanges && !plan);
  const [concepts, toggleConcepts] = useState(true),
    [connected, limit] = useState(
      !!plan &&
        proposals.every((c) => c.kind !== "binding" || !!c.proposal.class_id),
    );
  const [key, pick] = useState(
      focusedClass
        ? classKey(focusedClass)
        : ["draft", "progress"].includes(initial)
          ? ""
          : initial,
    ),
    [q, query] = useState(""),
    [local, focus] = useState(false);
  const [panel, open] = useState(
    initial === "progress" ? "progress" : "detail",
  );
  const [task, chooseTask] = useState(plan?.task || "");
  const [wide, expand] = useState(false);
  const aside = useRef<HTMLElement>(null);
  const activeTask =
    info.tasks.find((t) => t.id === task)?.id || info.tasks[0]?.id || "";
  const board = useData<Board>(
    activeTask
      ? "/domains/" +
          encodeURIComponent(domain) +
          "/facts?" +
          params({ task: activeTask })
      : null,
    revision,
  );
  const scene = useMemo(
    () =>
      buildScene(model, res, types, proposals, {
        proposed,
        concepts,
        connected,
        pendingTypes: !plan && includeTypes,
      }),
    [
      model,
      res,
      types,
      proposals,
      proposed,
      concepts,
      connected,
      includeTypes,
      plan,
    ],
  );
  const without = useMemo(
    () =>
      buildScene(model, res, types, [], {
        proposed: false,
        concepts: true,
        connected: false,
        pendingTypes: false,
      }),
    [model, res, types],
  );
  const draft = useMemo(
    () =>
      buildScene(model, res, types, proposals, {
        proposed: true,
        concepts: true,
        connected: false,
        pendingTypes: !plan && includeTypes,
      }),
    [model, res, types, proposals, plan, includeTypes],
  );
  const all = [...scene.nodes, ...scene.edges];
  const words = normalizeText(q);
  function classTerms(i: Item) {
    if (i.kind !== "class") return [];
    const c = model.classes.find((t) => t.id === i.resource);
    if (!c) return [];
    return [
      c.en,
      ...c.aliases,
      ...classAttributes(
        c,
        model.data_properties,
        proposed ? attributes : [],
      ).map((r) => r.property.name),
    ];
  }
  const matches = words
    ? all.filter((i) =>
        [i.name, i.resource, ...(i.expressions || []), ...classTerms(i)].some(
          (s) => s && normalizeText(s).includes(words),
        ),
      )
    : all;
  const current =
    key && !words
      ? findItem(matches, key, model.history)
      : (proposed && plan
          ? matches.find((i) => i.action && i.kind !== "mapping")
          : undefined) ||
        matches.find((i) => i.kind === "predicate") ||
        matches.find((i) => i.kind === "parent") ||
        matches[0];
  const shown = useMemo(
    () => (local && current ? neighbourhood(scene, current) : scene),
    [local, current, scene],
  );
  const total = (kind: Item["kind"]) =>
    [...without.nodes, ...without.edges].filter((i) => i.kind === kind).length;
  const pendingTypes = types.filter((t) =>
    ["pending", "hold"].includes(t.status),
  ).length;
  const changes = [...draft.nodes, ...draft.edges].filter(
    (i) => !!i.action && i.kind !== "mapping",
  );
  const canCompare = countChanges > 0 || (!plan && pendingTypes > 0);
  const attributeMark = (p: { enabled: boolean; base: number }) =>
    !p.enabled ? "remove" : p.base ? "edit" : "add";
  function showPanel(next: string) {
    open(next);
    expand(false);
    if (window.matchMedia("(max-width:880px)").matches)
      aside.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  }
  function select(id: string) {
    pick(id);
    query("");
    open("detail");
  }
  function mode(enabled: boolean) {
    compare(enabled);
    focus(false);
    query("");
    open("detail");
    if (enabled && !countChanges && !plan) toggleTypes(true);
    const target = enabled ? draft : without;
    if (!target.edges.length) limit(false);
    if (!findItem([...target.nodes, ...target.edges], key, model.history))
      pick("");
  }
  const count = (k: Item["kind"]) =>
    [...draft.nodes, ...draft.edges].filter(
      (i) => i.kind === k && i.mark !== "remove",
    ).length;
  return (
    <div
      className={
        "atlas-work" +
        (plan ? " atlas-embedded" : "") +
        (wide ? " atlas-wide" : "") +
        (proposed && all.length > 30 ? " atlas-dense" : "")
      }
    >
      <div className="atlas-ribbon">
        <div className="atlas-switch" aria-label="显示配置">
          <button aria-pressed={!proposed} onClick={() => mode(false)}>
            生效图谱
          </button>
          <button
            aria-pressed={proposed}
            onClick={() => mode(true)}
            disabled={!canCompare}
          >
            叠加拟议 <b>{countChanges || (!plan ? pendingTypes : 0)}</b>
          </button>
        </div>
        <div className="atlas-counts">
          {(
            [
              ["class", "本体类"],
              ["parent", "上下位"],
              ["predicate", "对象属性"],
              ["concept", "概念"],
            ] as const
          ).map(([kind, label]) => (
            <span key={kind}>
              {label} <b>{total(kind)}</b>
              {proposed && count(kind) !== total(kind) && (
                <em> → {count(kind)}</em>
              )}
            </span>
          ))}
        </div>
        {!plan && (
          <button
            className="atlas-progress-link"
            aria-pressed={panel === "progress"}
            onClick={() =>
              showPanel(panel === "progress" ? "detail" : "progress")
            }
          >
            <Activity size={16} />
            建设进度
            <ChevronRight size={14} />
          </button>
        )}
      </div>
      <div className="atlas-grid">
        <section className="atlas-stage">
          <div className="atlas-filter">
            <label className="atlas-search">
              <Search size={15} />
              <input
                aria-label="搜索图谱资源"
                type="search"
                placeholder="搜索类、属性、概念"
                value={q}
                onChange={(e) => {
                  query(e.target.value);
                  open("detail");
                  focus(false);
                }}
              />
            </label>
            <select
              aria-label="选择图谱资源"
              value={current?.id || ""}
              onChange={(e) => select(e.target.value)}
            >
              {!current && (
                <option value="">
                  {matches.length ? "选择图谱资源" : "未找到资源"}
                </option>
              )}
              {matches.map((i) => (
                <option key={i.id} value={i.id}>
                  {titles[i.kind]} · {i.name}
                  {i.library ? " · " + i.library : ""}
                  {i.mark !== "live" ? " · " + marks[i.mark] : ""}
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-pressed={local}
              disabled={!current}
              onClick={() => focus(!local)}
            >
              <Focus size={15} />
              {local ? "返回全景" : "只看邻接"}
            </button>
            <button
              className="atlas-expand"
              onClick={() => expand(!wide)}
              aria-pressed={wide}
            >
              <Layers size={15} />
              {wide ? "展开详情" : "放大画布"}
            </button>
          </div>
          <div className="atlas-viewport">
            <Canvas
              scene={shown}
              current={current}
              select={(id) => {
                select(id);
                if (wide) expand(false);
              }}
            />
            {(!shown.nodes.length || !matches.length) && (
              <div className="atlas-no-data">
                <Network size={29} />
                {!matches.length && words ? (
                  <>
                    <h3>没有匹配的资源</h3>
                    <button className="text-link" onClick={() => query("")}>
                      清空搜索
                    </button>
                  </>
                ) : connected ? (
                  <>
                    <h3>当前没有连线</h3>
                    <button className="text-link" onClick={() => limit(false)}>
                      显示未连接的类
                    </button>
                  </>
                ) : (
                  <>
                    <h3>还没有生效的本体类</h3>
                    <p>先维护语义类型，审核通过后即可查看类层级。</p>
                    <Button size="sm" onClick={() => go("types", domain)}>
                      维护语义类型 <ArrowRight />
                    </Button>
                  </>
                )}
              </div>
            )}
            {proposed && (
              <button
                className="atlas-draft-note"
                onClick={() => showPanel("changes")}
              >
                拟议结构 · 未生效
                {draft.warnings.length > 0
                  ? " · 有 " + draft.warnings.length + " 项需核对"
                  : ""}{" "}
                ↗
              </button>
            )}
          </div>
          <div className="atlas-legend">
            <span>
              <i />
              对象属性
            </span>
            <span>
              <i className="parent" />
              指向上位类
            </span>
            <label>
              <input
                type="checkbox"
                checked={concepts}
                onChange={(e) => toggleConcepts(e.target.checked)}
              />
              概念映射
            </label>
            <label>
              <input
                type="checkbox"
                checked={!connected}
                onChange={(e) => limit(!e.target.checked)}
              />
              未连接节点
            </label>
            {proposed && !plan && !!pendingTypes && (
              <label>
                <input
                  type="checkbox"
                  checked={includeTypes}
                  onChange={(e) => toggleTypes(e.target.checked)}
                />
                待审类 {pendingTypes}
              </label>
            )}
            {proposed && (
              <span>
                <i className="draft" />
                拟议变更
              </span>
            )}
            {current && (
              <button
                className="text-link atlas-phone-detail"
                onClick={() => showPanel("detail")}
              >
                查看「{current.name}」详情与证据 ↓
              </button>
            )}
          </div>
        </section>
        <aside className="atlas-aside" ref={aside}>
          <div className="atlas-panels">
            <button
              aria-pressed={panel === "detail"}
              onClick={() => open("detail")}
            >
              详情与证据
            </button>
            <button
              aria-pressed={panel === "changes"}
              onClick={() => open("changes")}
            >
              变更对照
            </button>
            {!plan && (
              <button
                aria-pressed={panel === "progress"}
                onClick={() => open("progress")}
              >
                建设进度
              </button>
            )}
          </div>
          <div
            className="atlas-scroll"
            key={panel + current?.id + proposed + revision}
          >
            {panel === "progress" ? (
              <Progress
                domain={domain}
                model={model}
                res={res}
                info={info}
                task={activeTask}
                board={board}
                overlay={() => mode(true)}
              />
            ) : panel === "changes" ? (
              <div className="atlas-detail">
                <h2>
                  {countChanges} 项{plan ? "所选变更" : "待处理变更"}
                </h2>
                <p>
                  叠加显示申请的结构差异。以“检查并预览”的依赖、版本与原文回放结果为准。
                </p>
                {draft.warnings.map((w) => (
                  <p className="atlas-amber" key={w}>
                    {w}
                  </p>
                ))}
                <div className="atlas-line">
                  {(["add", "edit", "remove"] as const).map((m) => (
                    <span className="atlas-tag" key={m} data-mark={m}>
                      {marks[m]}{" "}
                      {changes.filter((i) => i.mark === m).length +
                        attributes.filter(
                          (c) => attributeMark(c.proposal) === m,
                        ).length}
                    </span>
                  ))}
                </div>
                {!plan && !!proposals.length && (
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
                          ids: proposals.map((c) => c.id),
                          task: activeTask,
                          method: "all",
                        }),
                      )
                    }
                  >
                    带入变更集 <ArrowRight />
                  </Button>
                )}
                {proposals.map((c) => {
                  const mark = changes.find((i) => i.action === c.id)?.mark;
                  return (
                    <div key={c.id} className="atlas-diff">
                      <button
                        disabled={!mark}
                        onClick={() => {
                          mode(true);
                          limit(false);
                          toggleConcepts(true);
                          select(c.id);
                        }}
                      >
                        <span
                          className="atlas-tag"
                          data-mark={mark || "remove"}
                        >
                          {mark ? marks[mark] : "未叠加"}
                        </span>{" "}
                        {c.name}
                      </button>
                      <button
                        className="text-link"
                        onClick={() =>
                          go("ontology", domain, "review", "", c.id)
                        }
                      >
                        审核项 ↗
                      </button>
                    </div>
                  );
                })}
                {!!attributes.length && (
                  <small>数据属性在所属类中叠加，不参与关系映射试算。</small>
                )}
                {attributes.map((c) => {
                  const mark = attributeMark(c.proposal);
                  const owner = model.classes.find(
                    (t) => t.id === c.proposal.class_id,
                  );
                  return (
                    <div key={c.id} className="atlas-diff">
                      <button
                        disabled={!owner}
                        onClick={() => {
                          mode(true);
                          limit(false);
                          select(classKey(c.proposal.class_id));
                        }}
                      >
                        <span className="atlas-tag" data-mark={mark}>
                          {marks[mark]}
                        </span>{" "}
                        {owner?.name || "所属类待核"} · {c.proposal.name}
                      </button>
                      <button
                        className="text-link"
                        onClick={() =>
                          go("ontology", domain, "review", "", c.id)
                        }
                      >
                        审核项 ↗
                      </button>
                    </div>
                  );
                })}
                {!countChanges && (
                  <small>目前没有待审核或待发布的属性和映射。</small>
                )}
              </div>
            ) : current ? (
              <AtlasDetails
                domain={domain}
                item={current}
                select={select}
                scene={scene}
                model={model}
                res={res}
                info={info}
                task={activeTask}
                board={board}
                chooseTask={chooseTask}
                embedded={!!plan}
                proposed={proposed}
                concepts={concepts}
                showConcepts={() => toggleConcepts(true)}
              />
            ) : (
              <div className="atlas-detail">
                {key && !words ? (
                  <>
                    <p>当前视图没有此资源。请核对显示范围、审核状态或版本。</p>
                    {draft.warnings.map((w) => (
                      <p className="atlas-amber" key={w}>
                        {w}
                      </p>
                    ))}
                    <button
                      className="text-link"
                      onClick={() => {
                        limit(false);
                        toggleConcepts(true);
                        pick("");
                        focus(false);
                      }}
                    >
                      显示所有资源
                    </button>
                  </>
                ) : (
                  "选择一个类、概念或谓词查看依据。"
                )}
              </div>
            )}
          </div>
        </aside>
      </div>
      {!plan && (
        <div className="atlas-bottom">
          <BookOpenCheck size={16} />
          {!total("parent")
            ? "生效类尚未设置上位关系。"
            : "紫色箭头从下位类指向上位类。"}
          <button className="text-link" onClick={() => go("types", domain)}>
            维护类层级 ↗
          </button>
          <button
            className="text-link"
            onClick={() => go("graph-groups", domain, activeTask)}
          >
            从原文选证据 ↗
          </button>
          <button
            className="text-link"
            onClick={() => go("ontology", domain, "sets")}
          >
            试算映射影响 ↗
          </button>
        </div>
      )}
    </div>
  );
}
