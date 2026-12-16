"use client";

import { useCallback, useEffect, useState } from "react";
import {
  BookOpen,
  FolderOpen,
  ChevronRight,
  Download,
  Layers,
  LibraryBig,
  ListChecks,
  Network,
  Plus,
  Settings2,
  Tags,
  Users,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ConceptIndex, AliasView } from "@/components/concepts";
import { TaskList, TaskDetail, TaskForm } from "@/components/tasks";
import { DraftView } from "@/components/drafts";
import { ReviewView } from "@/components/review";
import { Settings, VersionView } from "@/components/manage";
import { Feedback } from "@/components/shared";
import { SemanticTypes } from "@/components/semantic-types";
import { Ontology } from "@/components/ontology";
import { Vocabulary } from "@/components/vocabulary";
import { Corpus } from "@/components/corpus";
import { FactWorkbench } from "@/components/facts";
import {
  go,
  useData,
  useRoute,
  type Candidates,
  type Catalog,
  type Concepts,
} from "@/lib/api";

export default function Workbench() {
  const route = useRoute(),
    [lib, setLib] = useState("research"),
    [team, setTeam] = useState("terms"),
    [version, setVersion] = useState("");
  const [revision, bump] = useState(0),
    [listRevision, resetLists] = useState(0),
    [notice, setNotice] = useState("");
  const refresh = () => bump((n) => n + 1);
  const scope = useCallback((id: string) => {
    setLib(id);
    localStorage.setItem("workbench.library", id);
  }, []);
  const teamScope = (id: string) => {
    setTeam(id);
    localStorage.setItem("workbench.team", id);
  };
  useEffect(() => {
    setLib(localStorage.getItem("workbench.library") || "research");
    setTeam(localStorage.getItem("workbench.team") || "terms");
  }, []);
  useEffect(() => {
    setVersion("");
  }, [lib]);
  useEffect(() => {
    if (!notice) return;
    const timeout = setTimeout(() => setNotice(""), 3400);
    return () => clearTimeout(timeout);
  }, [notice]);
  const { data: catalog, error } = useData<Catalog>("/catalog", revision);
  useEffect(() => {
    if (
      (route.view === "alias" || route.view === "drafts") &&
      route.library &&
      catalog?.libraries.some((l) => l.id === route.library)
    )
      scope(route.library);
  }, [route.view, route.library, catalog, scope]);
  const library =
    catalog?.libraries.find((l) => l.id === lib) || catalog?.libraries[0];
  const currentTeam = catalog?.teams.find((t) => t.id === team),
    tenant = catalog?.tenants.find((t) => t.id === currentTeam?.tenant);
  const graph = route.view.startsWith("graph"),
    types = route.view === "types",
    ontology = route.view === "ontology",
    corpus = route.view === "corpus",
    settings = route.view === "settings";
  const nested = ["alias", "task", "new", "graph-task", "graph-new"].includes(
    route.view,
  );
  const facts = route.view === "graph-review" || route.view === "graph-groups";
  const primary =
    !settings && !nested && !types && !corpus && !ontology && !facts;
  const domain =
    (types || corpus || ontology || facts) && route.id
      ? route.id
      : library?.domain || "";
  const totals = useData<Concepts>(
    library ? "/libraries/" + library.id + "/concepts?page_size=1" : null,
    revision,
  );
  const pending = useData<Candidates>(
    library
      ? "/libraries/" + library.id + "/candidates?status=pending&page_size=1"
      : null,
    revision,
    route.view === "tasks",
  );
  function selectLibrary(id: string) {
    scope(id);
    setVersion("");
    go(
      graph
        ? "graph"
        : route.view === "tasks"
          ? "tasks"
          : route.view === "lexicons"
            ? "lexicons"
            : "concepts",
    );
  }
  function submitted(id: string) {
    resetLists((n) => n + 1);
    refresh();
    go(graph ? "graph" : "tasks");
    setNotice("任务 " + id + " 已提交");
  }
  const nav = [
    ["concepts", "概念索引"],
    ["tasks", "发现任务"],
    ["review", "候选审校"],
    ["drafts", "概念草稿"],
    ["versions", "版本记录"],
    ["lexicons", "专业词表"],
  ];
  const view =
    nested ||
    settings ||
    graph ||
    types ||
    ontology ||
    corpus ||
    nav.some(([key]) => key === route.view)
      ? route.view
      : "concepts";
  return (
    <div className="workbench">
      <header className="topbar">
        <div className="topinner">
          <button className="brand" onClick={() => go("concepts")}>
            <span>
              <LibraryBig size={21} />
            </span>
            术语工作台
          </button>
          <nav className="mainnav" aria-label="主导航">
            <button
              aria-current={
                !graph && !settings && !types && !corpus && !ontology
                  ? "page"
                  : undefined
              }
              onClick={() => go("concepts")}
            >
              <BookOpen size={16} />
              词库管理
            </button>
            <button
              aria-current={graph ? "page" : undefined}
              onClick={() => go("graph")}
            >
              <Network size={16} />
              图谱抽取
            </button>
            <button
              aria-current={types ? "page" : undefined}
              onClick={() => go("types", domain)}
            >
              <Tags size={16} />
              语义类型
            </button>
            <button
              aria-current={ontology ? "page" : undefined}
              onClick={() => go("ontology", domain)}
            >
              <Layers size={16} />
              领域本体
            </button>
            <button
              aria-current={corpus ? "page" : undefined}
              onClick={() => go("corpus", domain)}
            >
              <FolderOpen size={16} />
              领域语料库
            </button>
          </nav>
          <Button
            variant="ghost"
            className="team-button"
            aria-label={`工作台设置 · ${tenant?.name || ""} / ${currentTeam?.name || "团队"}`}
            onClick={() => go("settings")}
          >
            <Users size={16} />
            <span>
              {tenant?.name} / {currentTeam?.name || "团队"}
            </span>
            <Settings2 size={15} />
          </Button>
        </div>
      </header>
      <main className="workspace">
        {!catalog || !library ? (
          <>
            <Feedback error={error} text="正在连接工作台…" />
            {error && (
              <Button variant="outline" onClick={refresh}>
                重新连接
              </Button>
            )}
          </>
        ) : (
          <>
            {corpus && (
              <Corpus
                key={domain + route.form + (route.unit || "")}
                domain={domain}
                initial={route.form}
                unit={route.unit}
                library={library.id}
                catalog={catalog}
                scope={scope}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
              />
            )}
            {types && (
              <SemanticTypes
                key={domain + team + route.form + route.library}
                initial={route.form}
                suggestion={route.library}
                catalog={catalog}
                domain={route.id || library.domain}
                team={team}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
                scope={scope}
              />
            )}
            {ontology && (
              <Ontology
                key={[domain, route.form, route.library, route.version].join(
                  "/",
                )}
                domain={domain}
                route={route}
                catalog={catalog}
                library={library}
                notify={setNotice}
              />
            )}
            {facts && (
              <FactWorkbench
                key={[domain, route.form, route.library, route.version].join(
                  "/",
                )}
                domain={domain}
                catalog={catalog}
                route={route}
                notify={setNotice}
              />
            )}
            {!settings && !types && !corpus && !ontology && !facts && (
              <div className="context">
                <Layers size={15} />
                <span>领域</span>
                <select
                  aria-label="当前领域"
                  value={library.domain}
                  onChange={(e) => {
                    const l = catalog.libraries.find(
                      (l) => l.domain === e.target.value,
                    );
                    if (l) selectLibrary(l.id);
                    else go("settings");
                  }}
                >
                  {catalog.domains.map((d) => (
                    <option value={d.id} key={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
                <ChevronRight size={13} />
                <span>词库</span>
                <select
                  aria-label="当前词库"
                  value={library.id}
                  onChange={(e) => selectLibrary(e.target.value)}
                >
                  {catalog.libraries
                    .filter((l) => l.domain === library.domain)
                    .map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.name}
                      </option>
                    ))}
                </select>
              </div>
            )}
            {primary && (
              <>
                <div className="hero">
                  <div>
                    <div className="title-row">
                      <h1>{graph ? "图谱抽取" : library.name}</h1>
                      <Badge variant="secondary" className="version-chip">
                        {library.version}
                      </Badge>
                    </div>
                    <p>
                      {graph
                        ? library.name + " · 实体、关系与原文证据"
                        : totals.data
                          ? totals.data.concept_count +
                            " 个概念　/　" +
                            totals.data.form_count +
                            " 条中英文写法"
                          : "正在读取词库…"}
                    </p>
                  </div>
                  <div className="actions">
                    {graph && (
                      <>
                        <Button
                          variant="outline"
                          onClick={() => go("graph-review", domain)}
                        >
                          <ListChecks />
                          事实审核
                        </Button>
                        <Button
                          variant="outline"
                          onClick={() => go("graph-groups", domain)}
                        >
                          <Layers />
                          关系聚合
                        </Button>
                      </>
                    )}
                    {view === "concepts" && (
                      <Button variant="outline" asChild>
                        <a
                          href={
                            "/api/libraries/" +
                            library.id +
                            "/versions/" +
                            (version || library.version) +
                            "/export"
                          }
                          download
                        >
                          <Download />
                          导出快照
                        </a>
                      </Button>
                    )}
                    {view !== "versions" && view !== "drafts" && (
                      <Button onClick={() => go(graph ? "graph-new" : "new")}>
                        <Plus />
                        {graph ? "新建抽取任务" : "提交发现任务"}
                      </Button>
                    )}
                  </div>
                </div>
                {!graph && (
                  <nav className="tabs" aria-label="词库页签">
                    {nav.map(([key, label]) => (
                      <button
                        key={key}
                        aria-current={view === key ? "page" : undefined}
                        onClick={() => go(key)}
                      >
                        {label}
                        {key === "review" && pending.data && (
                          <small>
                            {pending.data.total} 待审 ·{" "}
                            {pending.data.counts.hold || 0} 待核
                          </small>
                        )}
                      </button>
                    ))}
                  </nav>
                )}
              </>
            )}
            {view === "lexicons" && (
              <Vocabulary
                key={
                  library.id + "/" + team + "/" + route.id + "/" + route.form
                }
                library={library}
                initial={route.id}
                version={route.form}
                catalog={catalog}
                team={team}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
              />
            )}
            {(view === "concepts" || view === "alias") && (
              <div className="concept-page" hidden={view !== "concepts"}>
                <ConceptIndex
                  key={library.id}
                  lib={library.id}
                  domain={library.domain}
                  version={version}
                  setVersion={setVersion}
                  revision={revision}
                  refresh={refresh}
                />
              </div>
            )}
            <TaskList
              key={library.id + "-d-" + listRevision}
              lib={library.id}
              kind="discovery"
              active={view === "tasks"}
              revision={revision}
            />
            <TaskList
              key={library.id + "-g-" + listRevision}
              lib={library.id}
              kind="graph"
              active={view === "graph"}
              revision={revision}
            />
            {(view === "task" || view === "graph-task") && (
              <TaskDetail
                key={route.id}
                id={route.id}
                graph={graph}
                revision={revision}
                notify={setNotice}
                scope={scope}
              />
            )}
            {(view === "new" || view === "graph-new") && (
              <TaskForm
                key={library.id + view + route.id}
                initial={route.id}
                library={library}
                kind={graph ? "graph" : "discovery"}
                done={submitted}
              />
            )}
            {view === "review" && (
              <ReviewView
                key={library.id + route.id + route.form}
                lib={library.id}
                initial={route.form}
                members={catalog.members.filter((m) => m.team === team)}
                task={route.id}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
              />
            )}
            {view === "drafts" && (
              <DraftView
                key={library.id + route.id}
                domain={library.domain}
                lib={library.id}
                initial={route.id}
                members={catalog.members.filter((m) => m.team === team)}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
              />
            )}
            {view === "versions" && (
              <VersionView
                members={catalog.members.filter((m) => m.team === team)}
                key={library.id}
                lib={library.id}
                revision={revision}
                refresh={refresh}
                notify={setNotice}
              />
            )}
            {view === "alias" && (
              <AliasView
                lib={route.library || library.id}
                route={route}
                version={route.version || version}
                currentVersion={library.version}
                refresh={refresh}
              />
            )}
            {settings && (
              <Settings
                catalog={catalog}
                library={library}
                team={team}
                onLib={scope}
                onTeam={teamScope}
                refresh={refresh}
                notify={setNotice}
              />
            )}
          </>
        )}
      </main>
      {notice && (
        <div role="status" className="toast">
          {notice}
        </div>
      )}
    </div>
  );
}
