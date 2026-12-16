"use client";

import { useState } from "react";
import { Download, GitCompare, Plus, Send } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { OperationDialog, type Members, statuses } from "./lifecycle";
import { Feedback, Panel } from "./shared";
import { EvidenceEditor } from "./evidence-editor";
import { DefinitionBasis } from "./definition-field";
import {
  message,
  go,
  type Ownership,
  params,
  post,
  stamp,
  useData,
  type Catalog,
  type Difference,
  type Library,
  type Notify,
  type Versions,
} from "@/lib/api";

export function VersionView({
  lib,
  members,
  revision,
  refresh,
  notify,
}: {
  lib: string;
  members: Members;
  revision: number;
  refresh: () => void;
  notify: Notify;
}) {
  const { data, error } = useData<Versions>(
    "/libraries/" + lib + "/versions",
    revision,
  );
  const [old, setOld] = useState(""),
    [target, setTarget] = useState(""),
    [publishing, setPublishing] = useState(false);
  const left = old || data?.items[1]?.version || "",
    right = target || data?.current || "";
  const diff = useData<Difference[]>(
    left && right
      ? "/libraries/" + lib + "/diff?" + params({ base: left, target: right })
      : null,
    revision,
  );
  const links = useData<
    (Ownership & { id: string; term: string; code: string; start: number })[]
  >(
    right ? "/libraries/" + lib + "/versions/" + right + "/candidates" : null,
    revision,
  );
  if (!data) return <Feedback error={error} />;
  return (
    <div className="split">
      <section>
        <div className="heading">
          <h2>已发布版本</h2>
          <small>{data.items.length} 个快照</small>
        </div>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>版本号</th>
                <th>发布时间</th>
                <th>概念数</th>
                <th>快照</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((v) => (
                <tr key={v.version}>
                  <td>
                    <code>{v.version}</code>
                    {v.version === data.current && <small>当前版本</small>}
                  </td>
                  <td>{stamp(v.created)}</td>
                  <td>{v.count}</td>
                  <td>
                    <a
                      href={
                        "/api/libraries/" +
                        lib +
                        "/versions/" +
                        v.version +
                        "/export"
                      }
                      download
                    >
                      <Download size={14} /> JSONL
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <details className="history">
          <summary>
            {right} · 候选归属记录 {links.data?.length ?? ""}
          </summary>
          {links.error && <Feedback error={links.error} />}
          {!links.data?.length && (
            <small>该版本没有可回查的候选归属记录。</small>
          )}
          {links.data?.map((c) => (
            <div className="history-row" key={c.id}>
              <b>{c.term}</b> · {c.code} [{c.start}] →{" "}
              {c.target?.name || statuses[c.status]} <small>{c.concept}</small>
            </div>
          ))}
        </details>
        {data.items.length > 1 && (
          <>
            <h3 className="section-title">
              <GitCompare size={17} />
              比较版本
            </h3>
            <div className="toolbar">
              <select
                aria-label="基准版本"
                value={left}
                onChange={(e) => setOld(e.target.value)}
              >
                {data.items.map((v) => (
                  <option key={v.version}>{v.version}</option>
                ))}
              </select>
              <span>→</span>
              <select
                aria-label="目标版本"
                value={right}
                onChange={(e) => setTarget(e.target.value)}
              >
                {data.items.map((v) => (
                  <option key={v.version}>{v.version}</option>
                ))}
              </select>
            </div>
            {diff.error && <Feedback error={diff.error} />}{" "}
            {diff.data?.map((d) => (
              <div className="change" key={d.id}>
                <b>{d.after?.name || d.before?.name}</b>
                <code>{d.id}</code>
                <small>
                  {d.before
                    ? d.after
                      ? "概念或写法修订"
                      : "移除概念"
                    : "新增概念"}
                </small>
                {d.before && (
                  <p>
                    原记录　{d.before.definition}　
                    {d.before.forms.map((f) => f.text).join("、")}
                  </p>
                )}
                {d.after && (
                  <p>
                    新记录　{d.after.definition}　
                    {d.after.forms.map((f) => f.text).join("、")}
                  </p>
                )}
              </div>
            ))}
            {diff.data?.length === 0 && <Feedback text="两个版本内容相同。" />}
          </>
        )}
      </section>
      <Panel title="草稿变更" meta={data.current + " → 草稿"}>
        <h2>
          {data.draft.length
            ? data.draft.length + " 个概念待发布"
            : "草稿已同步"}
        </h2>
        <div className="actions draft-actions">
          <Button variant="outline" size="sm" onClick={() => go("drafts")}>
            管理草稿
          </Button>
          {!!data.draft.length && (
            <Button size="sm" onClick={() => setPublishing(true)}>
              <Send />
              预览整库发布
            </Button>
          )}
        </div>
        {data.draft.map((r) => (
          <div className="change" key={r.id}>
            <button className="text-link" onClick={() => go("drafts", r.id)}>
              {r.name}
            </button>
            <code>{r.id}</code>
            <p>{r.definition}</p>
            {r.definition_origin && (
              <DefinitionBasis
                origin={r.definition_origin}
                edited={r.definition !== r.definition_origin.definition}
              />
            )}
            {r.forms.length > 0 && (
              <EvidenceEditor
                lib={lib}
                concept={r.id}
                forms={r.forms.map((f) => f.text)}
                version={data.current}
                onSave={() => {
                  refresh();
                  notify("证据已保存至草稿");
                }}
              />
            )}
          </div>
        ))}
      </Panel>
      {publishing && (
        <OperationDialog
          lib={lib}
          members={members}
          title="发布预览"
          mode="publish"
          close={() => setPublishing(false)}
          reload={refresh}
          done={(r) => {
            setPublishing(false);
            setTarget(r.version || "");
            refresh();
            notify("已发布 " + r.version);
          }}
        />
      )}
    </div>
  );
}

export function Settings({
  catalog,
  library,
  team,
  onLib,
  onTeam,
  refresh,
  notify,
}: {
  catalog: Catalog;
  library: Library;
  team: string;
  onLib: (s: string) => void;
  onTeam: (s: string) => void;
  refresh: () => void;
  notify: Notify;
}) {
  const [domain, setDomain] = useState(library.domain),
    [tenant, setTenant] = useState(
      catalog.teams.find((t) => t.id === team)?.tenant ||
        catalog.tenants[0]?.id ||
        "",
    );
  const [kind, setKind] = useState("member"),
    [name, setName] = useState(""),
    [role, setRole] = useState("领域专家"),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const currentTeam = catalog.teams.find(
    (t) => t.id === team && t.tenant === tenant,
  );
  const libraries = catalog.libraries.filter((l) => l.domain === domain);
  const teams = catalog.teams.filter((t) => t.tenant === tenant);
  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const path: Record<string, string> = {
      domain: "/domains",
      library: "/domains/" + domain + "/libraries",
      tenant: "/tenants",
      team: "/tenants/" + tenant + "/teams",
      member: "/teams/" + team + "/members",
    };
    try {
      const created = await post<{ id: string }>(
        path[kind],
        kind === "member" ? { name, role } : { name },
      );
      if (kind === "tenant") setTenant(created.id);
      if (kind === "domain") setDomain(created.id);
      if (kind === "team") onTeam(created.id);
      if (kind === "library") onLib(created.id);
      refresh();
      notify("已添加 " + name);
      setName("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="hero">
        <div>
          <h1>工作台设置</h1>
          <p>领域、词库与团队成员</p>
        </div>
      </div>
      <div className="split">
        <section>
          <h2>信息资产</h2>
          <div className="toolbar">
            <label>
              领域{" "}
              <select
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
              >
                {catalog.domains.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              词库{" "}
              <select
                aria-label="设置中的词库"
                value={
                  libraries.some((l) => l.id === library.id) ? library.id : ""
                }
                onChange={(e) => onLib(e.target.value)}
              >
                <option value="" disabled>
                  选择词库
                </option>
                {libraries.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <h2 className="section-title">团队成员</h2>
          <div className="toolbar">
            <label>
              租户{" "}
              <select
                value={tenant}
                onChange={(e) => {
                  setTenant(e.target.value);
                  const t = catalog.teams.find(
                    (t) => t.tenant === e.target.value,
                  );
                  if (t) onTeam(t.id);
                }}
              >
                {catalog.tenants.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              团队{" "}
              <select
                value={currentTeam?.id || ""}
                onChange={(e) => onTeam(e.target.value)}
              >
                <option value="" disabled>
                  选择团队
                </option>
                {teams.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <table>
            <thead>
              <tr>
                <th>成员</th>
                <th>角色</th>
              </tr>
            </thead>
            <tbody>
              {catalog.members
                .filter((m) => m.team === currentTeam?.id)
                .map((m) => (
                  <tr key={m.id}>
                    <td>{m.name}</td>
                    <td>{m.role}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </section>
        <Panel title="添加记录" icon={<Plus size={17} />}>
          <form className="editor" onSubmit={add}>
            <label>
              类型
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {[
                  ["member", "团队成员"],
                  ["team", "租户下的团队"],
                  ["tenant", "租户"],
                  ["library", "领域下的词库"],
                  ["domain", "领域"],
                ].map(([k, v]) => (
                  <option value={k} key={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              名称
              <Input
                required
                value={name}
                maxLength={160}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            {kind === "member" && (
              <label>
                成员角色
                <Input
                  required
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                />
              </label>
            )}
            {error && <Feedback error={error} />}
            <Button
              type="submit"
              disabled={busy || (kind === "member" && !currentTeam)}
            >
              <Plus />
              添加
            </Button>
          </form>
        </Panel>
      </div>
    </>
  );
}
