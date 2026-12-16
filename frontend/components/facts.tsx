"use client";

import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Download,
  FileInput,
  Layers,
  ListChecks,
  RefreshCw,
} from "lucide-react";
import {
  go,
  useData,
  params,
  post,
  message,
  stamp,
  type Catalog,
  type Notify,
  type Route,
} from "@/lib/api";
import { type Board, type Scope, type Stats, pretty, actor } from "@/lib/facts";
import { Button } from "./ui/button";
import { Dialog, DialogTitle, DialogTrigger, DialogContent } from "./ui/dialog";
import { Feedback, SearchBox } from "./shared";
import { ReviewList } from "./fact-review";
import { GroupList } from "./fact-groups";
import { OntologyGuide } from "./ontology-guide";
import "./facts.css";

const fields: Record<string, string> = {
  library: "词库",
  task: "任务",
  corpus_version: "语料版本",
  source: "来源",
  method: "抽取方式",
  status: "审核状态",
  mapping: "映射状态",
  conclusion: "证据结论",
};

function Metrics({ s, groups }: { s: Stats; groups: number }) {
  const numbers = [
    ["关系行", s.rows],
    ["去重后", s.distinct],
    ["谓词位置", s.positions],
    ["独立文档", s.documents],
    ["来源家族", s.families],
    ["关系组", groups],
    ["支持", s.classifications.support || 0],
    ["反例", s.classifications.counter || 0],
    ["分歧", s.classifications.dispute || 0],
  ];
  return (
    <div className="fact-metrics">
      {numbers.map(([label, n]) => (
        <div key={label}>
          <strong>{n}</strong>
          <span>{label}</span>
        </div>
      ))}
    </div>
  );
}

type Batch = {
  batch: string;
  metadata: Record<string, string>;
  rows: {
    id: string;
    unit: string;
    subject: { text: string };
    predicate: string;
    object: { text: string };
    polarity: string;
    modality: string;
  }[];
  imported?: { actor: string; created: string };
};
function Import({
  scope,
  task,
  tasks,
  onDone,
}: {
  scope: Scope;
  task: string;
  tasks: string[];
  onDone: (t: string) => void;
}) {
  const [open, setOpen] = useState(false),
    [chosen, setChosen] = useState(""),
    [busy, setBusy] = useState(false),
    [warning, setWarning] = useState("");
  const path = scope.root + "/fact-imports";
  const { data, error } = useData<Batch[]>(
    open && chosen ? path + "?" + params({ task: chosen }) : null,
    scope.revision,
  );
  async function commit(batch: string) {
    setBusy(true);
    setWarning("");
    try {
      const result = await post<{ count: number; created: boolean }>(path, {
        batch,
        expert: scope.expert,
        task: chosen,
      });
      scope.notify(
        (result.created ? "已导入 " : "此批已导入 ") +
          result.count +
          " 条 P1 提议",
      );
      onDone(chosen);
      setOpen(false);
    } catch (e) {
      setWarning(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (busy) return;
        setChosen(task || tasks[0] || "");
        setWarning("");
        setOpen(v);
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <FileInput />
          导入 P1
        </Button>
      </DialogTrigger>
      <DialogContent className="fact-import" aria-describedby={undefined}>
        <DialogTitle>预览 P1 优先复核提议</DialogTitle>
        <div className="fact-line">
          图谱任务
          <select
            aria-label="导入到任务"
            value={chosen}
            disabled={busy}
            onChange={(e) => {
              setChosen(e.target.value);
              setWarning("");
            }}
          >
            {tasks.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
          审核人　{actor(scope.catalog, scope.expert) || "未选择"}
        </div>
        <p className="muted">
          仅显示原件摘要、语料版本、图谱指纹和原文区间均通过核对的本地包。导入后全部待审，原图保持不变。
        </p>
        {!chosen ? (
          <p>当前领域没有图谱任务。</p>
        ) : !data ? (
          <Feedback error={error} />
        ) : !data.length ? (
          <p>没有匹配此任务的可用提议包。</p>
        ) : (
          data.map((b) => (
            <section key={b.batch}>
              <h3>
                {b.metadata.version} · {b.rows.length} 条 ·{" "}
                {b.metadata.corpus_version}
              </h3>
              <small>
                {b.metadata.qwen_model}　批次 {b.batch.slice(0, 12)}
              </small>
              <ol>
                {b.rows.map((r) => (
                  <li key={r.id}>
                    <code>{r.unit}</code>　{r.subject.text} → {r.predicate} →{" "}
                    {r.object.text}　
                    <small>
                      {r.polarity} · {r.modality}
                    </small>
                  </li>
                ))}
              </ol>
              {b.imported ? (
                <p>
                  已由 {actor(scope.catalog, b.imported.actor)} 于{" "}
                  {stamp(b.imported.created)} 导入
                </p>
              ) : (
                <Button
                  disabled={busy || !scope.expert}
                  onClick={() => commit(b.batch)}
                >
                  确认导入 {b.rows.length} 条待审提议
                </Button>
              )}
            </section>
          ))
        )}
        {warning && (
          <p className="error" role="alert">
            {warning}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function FactWorkbench({
  domain,
  catalog,
  route,
  notify,
}: {
  domain: string;
  catalog: Catalog;
  route: Route;
  notify: Notify;
}) {
  const groups = route.view === "graph-groups",
    root = "/domains/" + encodeURIComponent(domain);
  const experts = catalog.members.filter((m) =>
    ["专家", "领域专家"].includes(m.role),
  );
  const [expert, setExpert] = useState(experts[0]?.id || ""),
    [revision, bump] = useState(0);
  const [filters, setFilters] = useState<Record<string, string>>({
    task: route.form,
  });
  const [query, setQuery] = useState(""),
    [ref, setRef] = useState(route.library || "");
  const [opts, setOpts] = useState<Board["options"]>({});
  const refresh = () => bump((v) => v + 1);
  const scope = {
    root,
    domain,
    catalog,
    notify,
    expert,
    revision,
    refresh,
    focusFact: setRef,
  };
  const path = root + "/facts?" + params(filters);
  const { data, error } = useData<Board>(path, revision);
  useEffect(() => {
    if (data) setOpts(data.options);
  }, [data]);
  useEffect(() => {
    const t = setTimeout(
      () => setFilters((f) => ((f.q || "") === query ? f : { ...f, q: query })),
      260,
    );
    return () => clearTimeout(t);
  }, [query]);
  function change(key: string, value: string) {
    setRef("");
    setFilters((f) => ({
      ...f,
      [key]: value,
      ...(key === "library" ? { task: "" } : {}),
    }));
  }
  function reset(f: Record<string, string> = {}) {
    setQuery("");
    setRef("");
    setFilters(f);
    refresh();
  }
  const tasks = Object.keys(opts.task || {})
    .sort()
    .reverse();
  const label = (key: string, id: string, name: string) =>
    key === "library"
      ? catalog.libraries.find((l) => l.id === id)?.name || id
      : key === "corpus_version"
        ? name + " · " + id
        : pretty(id);
  const tab = (view: string) =>
    go(view, domain, route.form, route.library || "");
  return (
    <section className="fact-work">
      <div className="fact-line fact-top">
        <button
          className="back"
          onClick={() =>
            route.form ? go("graph-task", route.form) : go("graph")
          }
        >
          <ArrowLeft size={14} />
          {route.form || "图谱抽取"}
        </button>
        <select
          aria-label="审核领域"
          value={domain}
          onChange={(e) => go(route.view, e.target.value)}
        >
          {catalog.domains.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
        <div className="fact-switch">
          <button aria-pressed={!groups} onClick={() => tab("graph-review")}>
            <ListChecks size={16} />
            事实审核
          </button>
          <button aria-pressed={groups} onClick={() => tab("graph-groups")}>
            <Layers size={16} />
            关系聚合
          </button>
        </div>
        <div className="fact-line fact-actions">
          {groups && (
            <>
              <OntologyGuide
                compact
                initial="suggest"
                domain={domain}
                task={filters.task}
              />
              <Button
                size="sm"
                variant="outline"
                onClick={() => go("ontology", domain)}
              >
                本体图谱
              </Button>
            </>
          )}
          <label>
            审核人{" "}
            <select
              aria-label="审核人"
              value={expert}
              onChange={(e) => setExpert(e.target.value)}
            >
              {!experts.length && <option value="">无领域专家</option>}
              {experts.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
          {!groups && (
            <Import
              scope={scope}
              task={filters.task}
              tasks={tasks}
              onDone={(task) => reset({ task, source: "p1" })}
            />
          )}
          <Button size="sm" variant="outline" asChild>
            <a href={"/api" + path} download={"facts-" + domain + ".json"}>
              <Download />
              导出
            </a>
          </Button>
          <Button
            size="icon-sm"
            variant="outline"
            aria-label="刷新审核数据"
            onClick={refresh}
          >
            <RefreshCw />
          </Button>
        </div>
      </div>
      <div className="fact-filters">
        <SearchBox
          value={query}
          onChange={(v) => {
            setQuery(v);
            setRef("");
          }}
          hint="主谓宾、类型、位置或说明"
        />
        {Object.entries(fields).map(([key, title]) => (
          <select
            key={key}
            aria-label={title}
            title={title}
            value={filters[key] || ""}
            onChange={(e) => change(key, e.target.value)}
          >
            <option value="">全部{title}</option>
            {filters[key] && !opts[key]?.[filters[key]] && (
              <option value={filters[key]}>{pretty(filters[key])}</option>
            )}
            {Object.entries(opts[key] || {}).map(([id, name]) => (
              <option key={id} value={id}>
                {label(key, id, name)}
              </option>
            ))}
          </select>
        ))}
        <button className="text-link" onClick={() => reset()}>
          重置
        </button>
      </div>
      {!data ? (
        <Feedback error={error} text="正在核对原文证据…" />
      ) : (
        <>
          <Metrics s={data.stats} groups={data.groups.length} />
          {!data.items.length ? (
            <Feedback text="此范围内没有可审核的记录。可重置筛选或选择其他任务。" />
          ) : groups ? (
            <GroupList key={path} board={data} scope={scope} initial={ref} />
          ) : (
            <ReviewList key={path} board={data} scope={scope} initial={ref} />
          )}
        </>
      )}
    </section>
  );
}
