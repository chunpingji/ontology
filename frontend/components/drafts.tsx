"use client";

import { useState } from "react";
import { Send } from "lucide-react";
import {
  go,
  useData,
  type Concept,
  type Difference,
  type Notify,
} from "@/lib/api";
import { Button } from "./ui/button";
import { Feedback, Pager, Panel, SearchBox, usePages } from "./shared";
import {
  Compare,
  OperationDialog,
  useChecked,
  type Members,
} from "./lifecycle";
import { ConceptEditor } from "./concept-editor";
import { EvidenceEditor } from "./evidence-editor";
import { DefinitionBasis } from "./definition-field";
import { RelatedSuggestions } from "./modeling";

type Draft = Difference & {
  after: Concept;
  candidates: {
    id: string;
    term: string;
    code: string;
    start: number;
    status: string;
    correction: boolean;
  }[];
};
type DraftDialog =
  { mode: "publish"; ids?: string[] } | { mode: "discard"; rows: Draft[] };

function kind(d: Draft) {
  return d.before ? "修改草稿" : "新增草稿";
}
export function DraftView({
  domain,
  lib,
  initial,
  members,
  revision,
  refresh,
  notify,
}: {
  domain: string;
  lib: string;
  initial: string;
  members: Members;
  revision: number;
  refresh: () => void;
  notify: Notify;
}) {
  const { data, error } = useData<{ base: string; items: Draft[] }>(
    "/libraries/" + lib + "/drafts",
    revision,
  );
  const [q, query] = useState(""),
    [type, filter] = useState(""),
    [selected, select] = useState(initial);
  const [dialog, open] = useState<DraftDialog>();
  const checked = useChecked<Draft>(),
    pages = usePages(10);
  const rows = (data?.items || []).filter(
    (d) =>
      (!type || type === kind(d)) &&
      [
        d.id,
        d.after.name,
        d.after.type,
        d.after.en,
        ...d.after.forms.map((f) => f.text),
      ].some((v) => v?.toLowerCase().includes(q.trim().toLowerCase())),
  );
  const index = rows.findIndex((r) => r.id === selected);
  const page = Math.min(
    pages.page,
    Math.max(1, Math.ceil(rows.length / pages.size)),
  );
  const focusPage = index >= 0 ? Math.floor(index / pages.size) + 1 : page;
  const visible = rows.slice(
    (focusPage - 1) * pages.size,
    focusPage * pages.size,
  );
  const current = rows[index] || visible[0];
  const picked = rows.filter((row) => checked.has(row.id));
  const pager = {
    ...pages,
    setPage: (n: React.SetStateAction<number>) => {
      select("");
      pages.setPage(n);
    },
  };
  function reset() {
    pages.reset();
    select("");
    checked.clear();
  }
  function reload() {
    checked.clear();
    refresh();
  }
  function saved(r: Concept) {
    reset();
    query("");
    filter("");
    select(r.id);
    notify("已保存概念草稿");
  }
  function preview(rows: Draft[]) {
    open({ mode: "publish", ids: rows.map((row) => row.id) });
  }
  if (!data) return <Feedback error={error} />;
  const adding = data.items.filter((d) => !d.before).length;
  return (
    <div className="split compact review-split">
      <section className="list-pane" aria-label="概念草稿列表">
        <div className="heading">
          <h2>
            概念草稿 <small>{data.items.length}</small>
          </h2>
          <div className="actions">
            <ConceptEditor lib={lib} refresh={reload} onSaved={saved} />
            <Button
              size="sm"
              variant="outline"
              disabled={!data.items.length}
              onClick={() => open({ mode: "publish" })}
            >
              <Send />
              预览整库发布
            </Button>
          </div>
        </div>
        <div className="toolbar">
          <SearchBox
            value={q}
            hint="搜索概念、写法、类型或 ID"
            onChange={(v) => {
              query(v);
              reset();
            }}
          />
          <select
            aria-label="草稿类型"
            value={type}
            onChange={(e) => {
              filter(e.target.value);
              reset();
            }}
          >
            <option value="">全部草稿 · {data.items.length}</option>
            <option value="新增草稿">新增草稿 · {adding}</option>
            <option value="修改草稿">
              修改草稿 · {data.items.length - adding}
            </option>
          </select>
        </div>
        {!!picked.length && (
          <div className="selection-bar">
            <b>已选 {picked.length} 个</b>
            <button className="text-link" onClick={checked.clear}>
              清空
            </button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => open({ mode: "discard", rows: picked })}
            >
              批量撤回
            </Button>
            <Button size="sm" onClick={() => preview(picked)}>
              <Send />
              批量发布
            </Button>
          </div>
        )}
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th className="pick-col">
                  <input
                    aria-label="全选本页草稿"
                    type="checkbox"
                    disabled={!visible.length}
                    checked={
                      !!visible.length &&
                      visible.every((d) => checked.has(d.id))
                    }
                    onChange={(e) => checked.toggle(visible, e.target.checked)}
                  />
                </th>
                <th>概念 / 语义类型</th>
                <th>草稿类型</th>
                <th>关联候选</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((d) => (
                <tr
                  key={d.id}
                  data-selected={d.id === current?.id}
                  onClick={() => select(d.id)}
                >
                  <td className="pick-col" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={"选择 " + d.after.name}
                      checked={checked.has(d.id)}
                      onChange={(e) => checked.toggle([d], e.target.checked)}
                    />
                  </td>
                  <td>
                    <button
                      className="table-title"
                      onClick={() => select(d.id)}
                    >
                      {d.after.name}
                    </button>
                    <small>
                      {d.after.type} · {d.after.forms.length} 条写法
                    </small>
                  </td>
                  <td>
                    <span
                      className={
                        "type-badge " +
                        (d.before ? "type-pending" : "type-active")
                      }
                    >
                      {kind(d)}
                    </span>
                    {d.after.name === d.after.definition && (
                      <small>定义待核对</small>
                    )}
                  </td>
                  <td>
                    {d.candidates.length} 处
                    {d.candidates.some((c) => c.correction) && (
                      <small className="correction-label">涉及更正</small>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!rows.length && (
          <Feedback
            text={
              data.items.length
                ? "未找到符合条件的草稿。"
                : "暂无待发布的草稿。"
            }
          />
        )}
        <Pager
          data={{ page: focusPage, total: rows.length, page_size: pages.size }}
          pages={pager}
          label="草稿分页"
        />
      </section>
      {current && (
        <Panel key={current.id} title={kind(current)} meta={data.base}>
          <h2 className="lemma">{current.after.name}</h2>
          <small>
            {current.id} · {current.after.type}
          </small>
          <div className="actions draft-actions">
            <Button size="sm" onClick={() => preview([current])}>
              <Send />
              单条发布
            </Button>
            <ConceptEditor
              lib={lib}
              record={current.after}
              refresh={reload}
              onSaved={saved}
            />
            <Button
              size="sm"
              variant="outline"
              onClick={() => open({ mode: "discard", rows: [current] })}
            >
              {current.before ? "放弃修改" : "撤回草稿"}
            </Button>
          </div>
          <RelatedSuggestions
            domain={domain}
            library={lib}
            target={current.id}
          />
          <h4>关联候选 · {current.candidates.length} 处</h4>
          {current.candidates.map((c) => (
            <button
              key={c.id}
              className="draft-source"
              onClick={() => go("review", "", c.id)}
            >
              <b>{c.term}</b>
              <span>
                {c.code} · {c.start}　
                {c.correction
                  ? "有更正"
                  : c.status === "draft"
                    ? "已收录草稿"
                    : "已发布"}{" "}
                →
              </span>
            </button>
          ))}
          <h4>与发布版比较</h4>
          <Compare diff={current} />
          {current.after.definition_origin && (
            <DefinitionBasis
              origin={current.after.definition_origin}
              edited={
                current.after.definition !==
                current.after.definition_origin.definition
              }
            />
          )}
          {!!current.after.forms.length && (
            <EvidenceEditor
              lib={lib}
              concept={current.id}
              forms={current.after.forms.map((f) => f.text)}
              version={data.base}
              onSave={() => {
                reload();
                notify("证据已保存至草稿");
              }}
            />
          )}
        </Panel>
      )}
      {dialog && (
        <OperationDialog
          lib={lib}
          members={members}
          mode={dialog.mode}
          title={
            dialog.mode === "publish"
              ? "发布预览"
              : dialog.rows.length > 1
                ? "批量撤回草稿"
                : dialog.rows[0].before
                  ? "放弃修改"
                  : "撤回草稿"
          }
          publishIds={dialog.mode === "publish" ? dialog.ids : undefined}
          payload={
            dialog.mode === "publish"
              ? undefined
              : { ids: dialog.rows.map((d) => d.id) }
          }
          close={() => open(undefined)}
          reload={dialog.mode === "publish" ? refresh : reload}
          done={(r) => {
            notify(
              r.version && r.changes
                ? "已发布 " +
                    r.version +
                    " · " +
                    r.changes.length +
                    " 个概念" +
                    (r.remaining ? "，保留 " + r.remaining + " 个草稿" : "")
                : "已撤回 " +
                    r.count +
                    " 个草稿，影响 " +
                    r.affected +
                    " 处候选",
            );
            if (r.changes && r.remaining) {
              const released = new Set(r.changes);
              checked.toggle(
                checked.rows.filter((d) => released.has(d.id)),
                false,
              );
              if (released.has(selected)) select("");
            } else reset();
            open(undefined);
            refresh();
          }}
        >
          {dialog.mode === "discard" && (
            <>
              <p className="operation-hint">
                新增草稿将撤回，修改草稿将恢复发布版。新收录的候选退回待核，涉及的更正会取消。
              </p>
              {dialog.rows.map((d) => (
                <div className="decision-item" key={d.id}>
                  <b>{d.after.name}</b> · {d.after.type} · {kind(d)}
                  <small>{d.id}</small>
                </div>
              ))}
            </>
          )}
        </OperationDialog>
      )}
    </div>
  );
}
