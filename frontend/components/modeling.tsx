"use client";
import { useState } from "react";
import { ChangeLinks } from "./ontology-guide";
import { dataTypes, type HistoryItem } from "@/lib/ontology-map";
import {
  ArrowRight,
  BookOpenCheck,
  FilePlus2,
  GitMerge,
  RefreshCw,
} from "lucide-react";
import {
  go,
  message,
  params,
  post,
  stamp,
  useData,
  type Catalog,
  type Concepts,
  type Named,
} from "@/lib/api";
import {
  actor,
  pretty,
  triple,
  coord,
  type Board,
  type Evidence,
  type Fact,
  type Group,
  type Scope,
} from "@/lib/facts";
import {
  kinds,
  states,
  links,
  matches,
  quantityHint,
  type Fields,
  type Resources,
  type Summary,
  type Suggestion,
  type GovernanceProps,
} from "@/lib/modeling";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Feedback, SearchBox } from "./shared";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./ui/dialog";
import "./modeling.css";

const path = (domain: string) =>
  "/domains/" + encodeURIComponent(domain) + "/modeling";
export const experts = (catalog: Catalog) =>
  catalog.members.filter((m) => ["领域专家", "专家"].includes(m.role));
export function Expert({
  catalog,
  value,
  onChange,
}: {
  catalog: Catalog;
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <label>
      领域专家{" "}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {experts(catalog).map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
        {!value && <option value="">未设置专家</option>}
      </select>
    </label>
  );
}

export function RelatedSuggestions({
  domain,
  target,
  library,
}: {
  domain: string;
  target: string;
  library?: string;
}) {
  const { data } = useData<Resources>(path(domain));
  const rows =
    data?.items.filter(
      (s) =>
        s.destination?.id === target &&
        s.destination?.library === library &&
        s.status === "transferred",
    ) || [];
  if (!rows.length) return null;
  return (
    <div className="model-info">
      {rows.map((s) => (
        <div key={s.id}>
          <button
            className="text-link"
            onClick={() => go("ontology", domain, "suggestions", "", s.id)}
          >
            建模依据 · {s.count} 条证据 · 支持 {s.support} · 反例 {s.counter} ↗
          </button>
          <p>{s.fields.reason}</p>
        </div>
      ))}
    </div>
  );
}

function SelectField({
  label,
  items,
  name,
  value = "",
  optional = "",
  change,
}: {
  label: string;
  items: Named[];
  name: string;
  value?: string;
  optional?: string;
  change?: (v: string) => void;
}) {
  return (
    <label>
      {label}
      <select
        key={name + value}
        name={name}
        required={!optional}
        defaultValue={value}
        onChange={(e) => change?.(e.target.value)}
      >
        <option value="">{optional || "请选择"}</option>
        {items.map((v) => (
          <option key={v.id} value={v.id}>
            {v.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function ConceptPicker({
  library,
  value,
  initial,
}: {
  library: string;
  value?: string;
  initial: string;
}) {
  const [q, query] = useState(value || initial);
  const { data, error } = useData<Concepts>(
    library
      ? "/libraries/" +
          encodeURIComponent(library) +
          "/concepts?" +
          params({ q, page_size: 20 })
      : null,
  );
  return (
    <div className="model-pair">
      <label>
        查找已发布概念
        <Input
          value={q}
          placeholder="概念名称、写法或编号"
          onChange={(e) => query(e.target.value)}
        />
      </label>
      <SelectField
        key={data ? "loaded" : "loading"}
        name="concept"
        label="目标概念"
        items={
          data?.items.map((c) => ({
            id: c.id,
            name: c.name + " · " + c.type + " · " + c.id,
          })) || []
        }
        value={data?.items.length === 1 ? data.items[0].id : value}
      />
      {error && <p className="error">{error}</p>}
    </div>
  );
}

function FieldsEditor({
  resources: res,
  catalog,
  rows,
  initial,
  group,
  save,
  cancel,
  busy,
}: {
  resources: Resources;
  catalog: Catalog;
  rows: Fact[];
  initial?: Fields;
  group: string;
  save: (fields: Partial<Fields>) => void;
  cancel?: () => void;
  busy: boolean;
}) {
  const [kind, setKind] = useState(initial?.kind || "existing"),
    [name, setName] = useState(initial?.name || group);
  const [datatype, setDatatype] = useState<string>(
    initial?.datatype || "string",
  );
  const [lib, setLib] = useState(initial?.library || rows[0]?.library || "");
  const [link, setLink] = useState(initial?.link || "type_only"),
    [target, setTarget] = useState(initial?.target || "");
  const found = matches(res, rows, name);
  const quantity = quantityHint(rows);
  const suggested = new Set(found.existing.map((c) => c.id));
  const entries = Object.values(res.existing).sort(
    (a, b) => Number(suggested.has(b.id)) - Number(suggested.has(a.id)),
  );
  const active = res.predicates[target],
    reference = res.existing[target],
    cls = res.types.find((t) => t.id === target);
  const languages = Array.from(
    new Set(
      rows.filter((r) => r.located).map((r) => r.statement.predicate.text),
    ),
  );
  const tName = (id?: string) =>
    id ? res.types.find((t) => t.id === id)?.name || id : "不限类型";
  const title =
    kind === "data_property"
      ? "属性名称"
      : kind === "alias"
        ? "新增写法"
        : kind === "concept"
          ? "概念名称"
          : kind === "class"
            ? "类名称"
            : kind === "predicate"
              ? "规范谓词"
              : "记录标题";
  const defaults =
    initial?.kind === kind &&
    initial.target === target &&
    (!initial.library || initial.library === lib)
      ? initial
      : undefined;
  const similarConcepts = useData<Concepts>(
    kind === "concept" && lib && name.trim()
      ? "/libraries/" +
          encodeURIComponent(lib) +
          "/concepts?" +
          params({
            q: name.trim(),
            working: "true",
            exact: "true",
            page_size: 10,
          })
      : null,
  );
  function choose(k: string, id = "") {
    setKind(k);
    setTarget(id);
  }
  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = Object.fromEntries(new FormData(e.currentTarget)) as Record<
      string,
      string
    >;
    const list = (k: string) =>
      (fields[k] || "")
        .split(/\r?\n/)
        .map((v) => v.trim())
        .filter(Boolean);
    save({ ...fields, kind, zh: list("zh"), en: list("en") });
  }
  return (
    <form className="model-fields" onSubmit={submit}>
      <label>
        建议分流
        <select value={kind} onChange={(e) => choose(e.target.value)}>
          {Object.entries(kinds).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {quantity && kind !== "data_property" && !initial && (
        <div className="model-info">
          所选证据包含数值{quantity.unit && "（" + quantity.unit + "）"}
          。请核对它是通用属性还是一次观测。
          <button
            type="button"
            className="text-link"
            onClick={() => {
              setDatatype(quantity.datatype);
              choose("data_property");
            }}
          >
            建议为数据属性 ↗
          </button>
        </div>
      )}
      {(found.existing.length > 0 ||
        found.published.length > 0 ||
        found.classes.length > 0 ||
        found.drafts.length > 0) && (
        <div className="model-info">
          <strong>可能匹配的已有资源</strong>
          <div className="model-line">
            {found.existing.map((r) => (
              <button
                type="button"
                key={r.id}
                className="text-link"
                onClick={() => choose("existing", r.id)}
              >
                {r.name} · {states[r.status]}
              </button>
            ))}
            {found.published.map((r) => (
              <button
                key={r.id}
                type="button"
                className="text-link"
                disabled={!r.enabled}
                onClick={() => choose("expression", r.id)}
              >
                {r.name} · {r.enabled ? "已发布谓词" : "已停用谓词"}
              </button>
            ))}
            {found.classes.map((t) => (
              <button
                type="button"
                className="text-link"
                key={t.id}
                onClick={() => choose("parent", t.id)}
              >
                {t.name} · 生效类
              </button>
            ))}
            {found.drafts.map((s) => (
              <span key={s.id}>{s.fields.name} · 已有草稿</span>
            ))}
          </div>
        </div>
      )}
      <div key={kind} className="model-fields">
        {kind === "existing" && (
          <>
            <SelectField
              label="关联待审项"
              name="target"
              items={entries.map((r) => ({
                id: r.id,
                name:
                  (suggested.has(r.id) ? "推荐 · " : "") +
                  r.name +
                  " · " +
                  (r.kind === "predicate"
                    ? "对象属性"
                    : r.kind === "data_property"
                      ? "数据属性"
                      : kinds[r.kind]) +
                  " · " +
                  states[r.status],
              }))}
              value={target}
              change={setTarget}
            />
            {!entries.length && (
              <small>本领域没有可关联的变更，可选择其他建议类型。</small>
            )}
            {reference && (
              <div className="model-info">
                {reference.proposal.definition ||
                  links[reference.proposal.link || ""]}
                　
                {["binding", "data_property"].includes(reference.kind)
                  ? tName(reference.proposal.class_id)
                  : reference.kind === "class"
                    ? ""
                    : tName(reference.proposal.subject_type) +
                      " → " +
                      tName(reference.proposal.object_type)}
                <br />
                {reference.id} · 只追加证据，不改变审核结论
              </div>
            )}
          </>
        )}
        {["concept", "alias", "binding"].includes(kind) && (
          <SelectField
            label="目标词库"
            name="library"
            items={catalog.libraries.filter(
              (l) => l.id in res.versions.libraries,
            )}
            value={lib}
            change={(id) => {
              setLib(id);
              setTarget("");
            }}
          />
        )}
        {["binding", "alias"].includes(kind) && (
          <ConceptPicker
            key={lib + target}
            library={lib}
            value={defaults?.concept || target}
            initial={rows[0]?.statement.subject.text || ""}
          />
        )}
        {[
          "fact",
          "class",
          "predicate",
          "alias",
          "concept",
          "data_property",
        ].includes(kind) && (
          <label>
            {title}
            <Input
              name="name"
              required
              maxLength={
                ["predicate", "data_property"].includes(kind)
                  ? 80
                  : kind === "class"
                    ? 100
                    : 160
              }
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
        )}
        {!!similarConcepts.data?.items.length && (
          <div className="model-info">
            <strong>词库中已有相同名称或写法，请核对义项</strong>
            {similarConcepts.data.items.map((c) => (
              <div key={c.id} className="model-line">
                {c.name} · {c.type} · {c.draft ? "草稿" : "已发布"}
                {!c.draft && (
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => choose("binding", c.id)}
                  >
                    复用并建议映射
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        {kind === "binding" && (
          <>
            <SelectField
              label="映射方式"
              name="link"
              items={Object.entries(links)
                .filter(([k]) => k !== "none")
                .map(([id, name]) => ({ id, name }))}
              value={link}
              change={setLink}
            />
            {link === "resource" && (
              <label>
                资源标识
                <Input
                  name="resource_id"
                  defaultValue={defaults?.resource_id}
                  required
                  maxLength={300}
                />
              </label>
            )}
            <small>
              {link === "type_only"
                ? "只为抽取提供类型依据。"
                : "请核对概念与目标资源的语义关系，已有绑定将作为变更基线。"}
            </small>
          </>
        )}
        {["binding", "concept", "data_property"].includes(kind) && (
          <SelectField
            label="目标类"
            name="class_id"
            items={res.types}
            value={defaults?.class_id}
            optional={
              kind === "binding" && link === "resource" ? "不指定所属类" : ""
            }
          />
        )}
        {kind === "data_property" && (
          <>
            <div className="model-pair">
              <SelectField
                label="数据类型"
                name="datatype"
                items={Object.entries(dataTypes).map(([id, name]) => ({
                  id,
                  name,
                }))}
                value={datatype}
                change={setDatatype}
              />
              {["integer", "decimal"].includes(datatype) && (
                <label>
                  单位
                  <Input
                    name="unit"
                    maxLength={50}
                    defaultValue={defaults?.unit ?? quantity?.unit}
                  />
                </label>
              )}
            </div>
            <small>
              只为该类建议属性定义。原文中的实际值和条件随证据保留。
            </small>
            {res.data_properties
              ?.filter((p) => p.name === name.trim())
              .map((p) => (
                <small key={p.id}>
                  已有同名属性 · {tName(p.class_id)} · {dataTypes[p.datatype]} ·{" "}
                  {p.enabled ? "已启用" : "已停用"}
                </small>
              ))}
          </>
        )}
        {kind === "parent" && (
          <SelectField
            label="待修订的类"
            name="target"
            items={res.types}
            value={target}
            change={setTarget}
          />
        )}
        {["class", "parent"].includes(kind) && (
          <SelectField
            label="上位类"
            name="parent"
            items={res.types.filter((t) => t.id !== target)}
            value={defaults?.parent ?? cls?.parent}
            optional="无上位类"
          />
        )}
        {["concept", "predicate", "class", "parent", "data_property"].includes(
          kind,
        ) && (
          <label>
            定义
            <textarea
              key={target}
              name="definition"
              defaultValue={defaults?.definition || cls?.definition}
              maxLength={1500}
              rows={3}
              required={kind !== "parent"}
            />
          </label>
        )}
        {["expression", "scope"].includes(kind) && (
          <>
            <SelectField
              label="已发布谓词"
              name="target"
              items={Object.values(res.predicates).filter((p) => p.enabled)}
              value={target}
              change={setTarget}
            />
            {active ? (
              <div className="model-info">
                {active.definition} · {tName(active.subject_type)} →{" "}
                {tName(active.object_type)}
                <p>{active.expressions.join("、")}</p>
              </div>
            ) : (
              <small>
                仅可选择已启用的已发布谓词。待审项可通过“关联已有待审项”补充依据。
              </small>
            )}
          </>
        )}
        {["predicate", "scope"].includes(kind) && (
          <div className="model-pair" key={target}>
            <SelectField
              name="subject_type"
              label="主语类型"
              items={res.types}
              optional="不限类型"
              value={defaults?.subject_type ?? active?.subject_type}
            />
            <SelectField
              name="object_type"
              label="宾语类型"
              items={res.types}
              optional="不限类型"
              value={defaults?.object_type ?? active?.object_type}
            />
          </div>
        )}
        {["predicate", "expression"].includes(kind) && (
          <div className="model-pair">
            {(["zh", "en"] as const).map((lang) => (
              <label key={lang}>
                {lang === "zh" ? "中文" : "英文"}表达（每行一项）
                <textarea
                  name={lang}
                  rows={3}
                  defaultValue={(
                    defaults?.[lang] ||
                    languages.filter(
                      (v) => /[\u3400-\u9fff]/.test(v) === (lang === "zh"),
                    )
                  ).join("\n")}
                />
              </label>
            ))}
          </div>
        )}
      </div>
      <label>
        角色方向与适用语境
        <Input
          name="context"
          defaultValue={initial?.context}
          maxLength={1000}
          placeholder="主语、宾语分别指什么，何时不适用"
        />
      </label>
      <label>
        建模依据
        <textarea
          name="reason"
          required
          maxLength={1000}
          rows={2}
          defaultValue={initial?.reason}
          placeholder="说明是否值得复用及与已有资源的区别"
        />
      </label>
      <div className="model-line">
        <Button disabled={busy} type="submit">
          {initial ? "保存修改" : "保存建议草稿"}
        </Button>
        {cancel && (
          <Button variant="outline" type="button" onClick={cancel}>
            取消编辑
          </Button>
        )}
        <small>草稿不会改变图谱、词库或本体。</small>
      </div>
    </form>
  );
}

export function SuggestFromEvidence({
  scope,
  items,
  board,
  group,
}: {
  scope: Scope;
  items: Evidence[];
  board: Board;
  group: Group;
}) {
  const [open, show] = useState(false),
    [append, pick] = useState(""),
    [busy, wait] = useState(false),
    [warning, fail] = useState("");
  const root = path(scope.domain);
  const { data, error } = useData<Resources>(
    open ? root : null,
    scope.revision,
  );
  const rows = board.items.filter((r) =>
    items.some((i) => i.id === r.evidence_id),
  );
  const selected = data?.items.find((s) => s.id === append);
  async function save(fields?: Partial<Fields>) {
    if (!data) return;
    wait(true);
    fail("");
    try {
      const payload = {
        expert: scope.expert,
        items: items.map(({ id, token, rows }) => ({ id, token, rows })),
      };
      const saved = await post<{ id: string }>(
        root + (selected ? "/" + selected.id : ""),
        selected
          ? { ...payload, revision: selected.revision, action: "append" }
          : { ...payload, fields, base: data.base },
      );
      scope.notify(selected ? "已追加所选证据" : "已保存建模建议草稿");
      show(false);
      go("ontology", scope.domain, "suggestions", "", saved.id);
    } catch (e) {
      fail(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!busy) {
          show(v);
          pick("");
          fail("");
        }
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm" disabled={!scope.expert}>
          <FilePlus2 />
          发起建模建议
        </Button>
      </DialogTrigger>
      <DialogContent
        className="fact-import model-dialog"
        aria-describedby={undefined}
      >
        <DialogTitle>从证据发起建模建议</DialogTitle>
        <div className="model-info">
          <strong>{group.name}</strong>　{items.length} 条去重证据 ·{" "}
          {rows.length} 行 · 支持{" "}
          {items.filter((e) => e.classification === "support").length} · 反例{" "}
          {items.filter((e) => e.classification === "counter").length}
          <p>
            发起人 {actor(scope.catalog, scope.expert)}
            　待审记录仅作线索。仅引用当前选中范围的快照。
          </p>
        </div>
        {!data ? (
          <Feedback error={error} />
        ) : (
          <>
            <div className="model-fields">
              <SelectField
                label="处理方式"
                name="append"
                optional="新建建议"
                value={append}
                change={pick}
                items={data.items
                  .filter((s) => s.status === "draft")
                  .map((s) => ({
                    id: s.id,
                    name:
                      "追加至 " +
                      s.fields.name +
                      " · " +
                      kinds[s.fields.kind] +
                      " · " +
                      s.count +
                      " 条证据",
                  }))}
              />
            </div>
            {selected ? (
              <Button disabled={busy} onClick={() => save()}>
                追加证据到已有草稿
              </Button>
            ) : (
              <FieldsEditor
                resources={data}
                catalog={scope.catalog}
                rows={rows}
                group={group.name}
                save={save}
                busy={busy}
              />
            )}
          </>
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

function Snapshot({ r, domain }: { r: Suggestion; domain: string }) {
  return (
    <div className="model-evidence">
      {r.citations.map((c) => (
        <details key={c.id}>
          <summary>
            <span className="fact-tag" data-state={c.classification}>
              {pretty(c.classification)}
            </span>{" "}
            {c.name}　{triple(c.rows[0].statement)}　
            <small>{c.rows.length} 行</small>
          </summary>
          {c.note && <p>{c.note}</p>}
          {c.rows.map((v) => (
            <div key={v.id}>
              <button
                className="text-link"
                onClick={() => go("graph-review", domain, v.task, v.id)}
              >
                {v.task} · {v.unit} · {pretty(v.status)} · 修订 {v.revision} ↗
              </button>
              <p>
                {triple(v.statement)} · {v.statement.polarity} ·{" "}
                {v.statement.modality}　{coord(v.statement.predicate)}
              </p>
              <p>
                {[...v.statement.qualifiers, ...v.statement.conditions]
                  .map((s) => s.text)
                  .join("、")}
              </p>
              {v.status === "corrected" && (
                <small>原抽取　{triple(v.original)}</small>
              )}
              <small>
                {v.name} · {v.corpus_version} · {v.library} {v.version}
              </small>
              {Object.entries(v.quotes).map(([code, q]) => (
                <p key={code}>
                  <code>{code}</code>　{q.text}
                </p>
              ))}
            </div>
          ))}
        </details>
      ))}
    </div>
  );
}

function SuggestionPane({
  data: r,
  res,
  destinationEvent,
  domain,
  catalog,
  expert,
  refresh,
  notify,
}: {
  data: Suggestion;
  destinationEvent?: HistoryItem;
  res: Resources;
  domain: string;
  catalog: Catalog;
  expert: string;
  refresh: () => void;
  notify: GovernanceProps["notify"];
}) {
  const [edit, setEdit] = useState(false),
    [note, change] = useState(""),
    [busy, wait] = useState(false),
    [error, fail] = useState(""),
    [target, pick] = useState("");
  const [history, setHistory] = useState("");
  const root = path(domain) + "/" + r.id,
    f = r.fields,
    d = r.destination;
  const earlier = useData<Suggestion>(
    history ? root + "/revisions/" + history : null,
  );
  const rows = r.citations.flatMap((c) => c.rows);
  const attribute =
    f.kind === "data_property" || r.basis.existing?.kind === "data_property";
  const targets = res.items.filter(
    (s) =>
      s.id !== r.id &&
      s.status === "draft" &&
      s.fields.kind === f.kind &&
      (!attribute ||
        (s.fields.class_id === f.class_id &&
          s.fields.datatype === f.datatype &&
          s.fields.unit === f.unit &&
          s.fields.name === f.name)) &&
      s.fields.target === f.target &&
      s.fields.library === f.library &&
      s.fields.concept === f.concept,
  );
  const cls = (id: string) =>
    id ? res.types.find((t) => t.id === id)?.name || id : "不限类型";
  async function act(action: string, fields?: Partial<Fields>) {
    wait(true);
    fail("");
    try {
      await post(root, {
        expert,
        action,
        revision: r.revision,
        base: res.base,
        note,
        fields,
        ...(action === "reconfirm" ? { evidence_base: r.evidence_base } : {}),
        ...(action === "merge"
          ? {
              target,
              target_revision: targets.find((t) => t.id === target)?.revision,
            }
          : {}),
      });
      notify(
        action === "transfer" ? "建议已转交，未执行发布" : "建议记录已更新",
      );
      setEdit(false);
      change("");
      refresh();
    } catch (e) {
      fail(message(e));
    } finally {
      wait(false);
    }
  }
  function destination() {
    if (!d) return;
    if (d.kind === "draft") go("drafts", d.id, "", d.library || "");
    else if (d.kind === "type" || d.kind === "type_edit")
      go("types", domain, d.id, d.kind === "type_edit" ? r.id : "");
    else
      go(
        "ontology",
        domain,
        d.kind === "suggestion" ? "suggestions" : "review",
        "",
        d.id,
      );
  }
  return (
    <>
      <div className="model-line">
        <h2>{f.name}</h2>
        <span className="fact-tag">{kinds[f.kind]}</span>
        <strong>{states[r.status]}</strong>
      </div>
      <small>
        {r.id}　修订 {r.revision} · {actor(catalog, r.actor)} ·{" "}
        {stamp(r.created)}　建议快照 · 类型修订 {r.basis.classes} · 本体版本{" "}
        {r.basis.version}
      </small>
      {r.stale && (
        <p className="model-warning">
          来源已发生变化，请核对最新证据并更新快照。
        </p>
      )}
      {!edit && !r.stale && r.status === "draft" && (
        <p className="model-info">
          下一步，核对证据和建议内容，提交给领域专家核对。
        </p>
      )}
      {!edit && !r.stale && r.status === "submitted" && (
        <p className="model-info">
          下一步，核对证据和目标资源。转交后仍需在相应的维护或审核页面处理。
        </p>
      )}
      {!edit && d?.kind === "change" && (
        <div className="model-info">
          <div className="model-line">
            <strong>
              {res.existing[d.id]
                ? "关联项" +
                  states[res.existing[d.id].status] +
                  (attribute
                    ? "，请在所属类中查看拟议属性。"
                    : "，可先试算影响。")
                : destinationEvent?.status === "published"
                  ? "关联项已发布至 v" +
                    destinationEvent.version +
                    (attribute ? "。" : "。预览会沿用当前生效配置。")
                  : destinationEvent?.status === "rejected"
                    ? "关联项已驳回，请查看审核意见。"
                    : "关联项已离开待处理队列，请查看审核记录。"}
            </strong>
            {(res.existing[d.id] ||
              destinationEvent?.status === "published") && (
              <button
                className="text-link"
                onClick={() => go("ontology", domain, "map", "", d.id)}
              >
                在图上查看 ↗
              </button>
            )}
          </div>
          {!attribute &&
            !r.stale &&
            destinationEvent?.status !== "rejected" && (
              <ChangeLinks
                key={res.base}
                domain={domain}
                ids={[d.id]}
                rows={rows}
                suggestion={r.id}
                focus={d.id}
              />
            )}
        </div>
      )}
      {edit ? (
        <FieldsEditor
          resources={res}
          catalog={catalog}
          initial={f}
          rows={rows}
          group={f.name}
          busy={busy}
          save={(fields) => act("edit", fields)}
          cancel={() => setEdit(false)}
        />
      ) : (
        <>
          <div className="model-info">
            {f.definition && <p>{f.definition}</p>}
            {r.basis.existing && (
              <p>
                {r.basis.existing.id} · 建议创建时
                {states[r.basis.existing.status]}　
                {r.basis.existing.proposal.definition ||
                  links[r.basis.existing.proposal.link || ""]}
              </p>
            )}
            {f.library && (
              <p>
                {f.library} {r.basis.library}　{r.basis.concept_name}{" "}
                {f.concept}
              </p>
            )}
            {f.kind === "binding" && (
              <p>
                {links[f.link]}　{f.resource_id} {f.class_id && cls(f.class_id)}
              </p>
            )}
            {f.kind === "concept" && <p>类型　{cls(f.class_id)}</p>}
            {f.kind === "data_property" && f.datatype && (
              <p>
                所属类　{cls(f.class_id)} · {dataTypes[f.datatype]} {f.unit}
              </p>
            )}
            {["class", "parent"].includes(f.kind) && (
              <p>上位类　{f.parent ? cls(f.parent) : "无"}</p>
            )}
            {["predicate", "scope"].includes(f.kind) && (
              <p>
                {cls(f.subject_type)} → {cls(f.object_type)}
              </p>
            )}
            {r.basis.predicate && (
              <p>
                原范围　{cls(r.basis.predicate.subject_type)} →{" "}
                {cls(r.basis.predicate.object_type)}
              </p>
            )}
            {r.basis.type && (
              <p>
                原定义　{r.basis.type.definition}　原上位类{" "}
                {r.basis.type.parent ? cls(r.basis.type.parent) : "无"}
              </p>
            )}
            {(f.zh.length > 0 || f.en.length > 0) && (
              <p>表达　{[...f.zh, ...f.en].join("、")}</p>
            )}
            {f.context && <p>语境　{f.context}</p>}
            <p>依据　{f.reason}</p>
          </div>
          <h3>证据快照 · {r.citations.length} 条</h3>
          <small>
            {r.stats.rows} 行 · {r.stats.positions} 个原文位置 ·{" "}
            {r.stats.documents} 份文档 · {r.stats.families} 个来源家族
            <br />
            支持 {r.stats.classifications.support || 0} 条，来自{" "}
            {r.stats.support_positions} 个位置 · 反例{" "}
            {r.stats.classifications.counter || 0} 条 · 分歧{" "}
            {r.stats.classifications.dispute || 0} 条
          </small>
          <Snapshot r={r} domain={domain} />
          {r.evidence_error && <p className="error">{r.evidence_error}</p>}
          {r.latest_citations && (
            <div className="model-fields">
              <h3>最新证据 · {r.latest_citations.length} 条</h3>
              <Snapshot
                r={{ ...r, citations: r.latest_citations }}
                domain={domain}
              />
              <label>
                核对说明
                <Input
                  maxLength={1000}
                  value={note}
                  onChange={(e) => change(e.target.value)}
                  placeholder="说明变化及对建议的影响"
                />
              </label>
              <div className="model-line">
                <Button
                  disabled={busy || !expert || !note.trim()}
                  onClick={() => act("reconfirm")}
                >
                  重新核对证据
                </Button>
                <small>更新证据快照，保留原转交对象和审核状态。</small>
              </div>
            </div>
          )}
          {r.citations.every((c) => c.classification !== "support") && (
            <p className="model-warning">
              当前没有经审核的肯定支持证据，请结合语境和反例判断能否推广。
            </p>
          )}
          {d && (
            <Button variant="outline" size="sm" onClick={destination}>
              查看
              {
                (
                  {
                    change: "本体审核项",
                    type: "语义类型",
                    type_edit: "类型修订建议",
                    draft: "概念草稿",
                    suggestion: "合并目标",
                  } as Record<string, string>
                )[d.kind]
              }{" "}
              <ArrowRight />
            </Button>
          )}
          {!["merged", "transferred"].includes(r.status) && (
            <div className="model-fields">
              <label>
                处理说明
                <Input
                  maxLength={1000}
                  value={note}
                  onChange={(e) => change(e.target.value)}
                  placeholder="退回、驳回、重开、合并或结束时必填"
                />
              </label>
              <div className="model-line">
                {r.status === "draft" ? (
                  <>
                    {f.kind !== "fact" && (
                      <Button
                        disabled={busy || r.stale || !expert}
                        onClick={() => act("submit")}
                      >
                        提交核对
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => setEdit(true)}
                    >
                      编辑建议
                    </Button>
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => act("refresh")}
                    >
                      更新快照
                    </Button>
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => act("close")}
                    >
                      结束处理
                    </Button>
                  </>
                ) : r.status === "submitted" ? (
                  <>
                    <Button
                      disabled={busy || r.stale || !expert}
                      onClick={() => act("transfer")}
                    >
                      <BookOpenCheck />
                      {f.kind === "existing"
                        ? "确认关联"
                        : f.kind === "parent"
                          ? "转交类型维护"
                          : f.kind === "alias" || f.kind === "concept"
                            ? "转入词库草稿"
                            : "转入审核队列"}
                    </Button>
                    <Button
                      disabled={busy}
                      variant="outline"
                      onClick={() => act("return")}
                    >
                      退回修改
                    </Button>
                    <Button
                      disabled={busy}
                      variant="outline"
                      onClick={() => act("reject")}
                    >
                      驳回
                    </Button>
                  </>
                ) : (
                  <Button disabled={busy} onClick={() => act("reopen")}>
                    重新打开
                  </Button>
                )}
              </div>
              {r.status === "draft" && targets.length > 0 && (
                <div className="model-line">
                  <select
                    aria-label="合并建议目标"
                    value={target}
                    onChange={(e) => pick(e.target.value)}
                  >
                    <option value="">选择同类草稿</option>
                    {targets.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.fields.name} · {t.id}
                      </option>
                    ))}
                  </select>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!target || busy}
                    onClick={() => act("merge")}
                  >
                    <GitMerge />
                    合并证据并保留目标内容
                  </Button>
                </div>
              )}
            </div>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <details>
        <summary>处理历史 · {r.history.length}</summary>
        {r.history.map((h) => (
          <p key={h.revision}>
            <button
              className="text-link"
              onClick={() => setHistory(String(h.revision))}
            >
              #{h.revision}　{states[h.status]} · {actor(catalog, h.actor)} ·{" "}
              {stamp(h.created)}
            </button>
            　{h.note}
          </p>
        ))}
        {earlier.data && (
          <>
            <p>
              {earlier.data.fields.name}　{earlier.data.fields.reason}
            </p>
            <Snapshot r={earlier.data} domain={domain} />
          </>
        )}
      </details>
    </>
  );
}

export function Suggestions({
  catalog,
  domain,
  notify,
  initial,
  history,
  onRefresh,
}: GovernanceProps & { history: HistoryItem[]; onRefresh: () => void }) {
  const [revision, bump] = useState(0),
    [key, pick] = useState(initial),
    [q, query] = useState(""),
    [status, filter] = useState(""),
    [expert, select] = useState(experts(catalog)[0]?.id || "");
  const { data, error } = useData<Resources>(path(domain), revision);
  const list =
    data?.items.filter(
      (s) =>
        (!status || s.status === status) &&
        [s.id, s.fields.name, s.fields.reason, ...s.groups]
          .join(" ")
          .toLowerCase()
          .includes(q.trim().toLowerCase()),
    ) || [];
  const row = list.find((s) => s.id === key) || list[0];
  const detail = useData<Suggestion>(
    row ? path(domain) + "/" + row.id : null,
    revision,
  );
  const refresh = () => {
    bump((v) => v + 1);
    onRefresh();
  };
  if (!data) return <Feedback error={error} />;
  return (
    <section className="model-work">
      <div className="model-line">
        <SearchBox hint="搜索建议、义项或依据" value={q} onChange={query} />
        <select
          aria-label="建议状态"
          value={status}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="">全部状态</option>
          {[
            "draft",
            "submitted",
            "transferred",
            "rejected",
            "closed",
            "merged",
          ].map((k) => (
            <option key={k} value={k}>
              {states[k]}
            </option>
          ))}
        </select>
        <Expert catalog={catalog} value={expert} onChange={select} />
        <Button size="sm" variant="outline" onClick={refresh}>
          <RefreshCw />
          刷新
        </Button>
      </div>
      {!list.length ? (
        <div className="model-empty">
          <FilePlus2 />
          <h2>{data.items.length ? "未找到匹配的建议" : "从原文证据开始"}</h2>
          <p>
            在关系组中勾选证据，发起建议或追加到已有草稿。提交、转交与发布各自独立。
          </p>
          <Button onClick={() => go("graph-groups", domain)}>
            打开关系聚合 <ArrowRight />
          </Button>
        </div>
      ) : (
        <div className="model-grid">
          <aside>
            {list.map((s) => (
              <button
                className="model-row"
                key={s.id}
                aria-pressed={row === s}
                onClick={() => pick(s.id)}
              >
                <div className="model-line">
                  <strong>{s.fields.name}</strong>
                  <span className="fact-tag">{states[s.status]}</span>
                </div>
                <small>
                  {kinds[s.fields.kind]} · {s.count} 条证据 · 支持 {s.support} ·
                  反例 {s.counter}
                </small>
                <small>
                  {s.groups.join("、")} · {stamp(s.created)}
                </small>
              </button>
            ))}
          </aside>
          <section>
            {detail.data ? (
              <SuggestionPane
                key={detail.data.id + detail.data.revision}
                data={detail.data}
                destinationEvent={history.find(
                  (h) => h.id === detail.data?.destination?.id,
                )}
                res={data}
                catalog={catalog}
                domain={domain}
                expert={expert}
                notify={notify}
                refresh={refresh}
              />
            ) : (
              <Feedback error={detail.error} />
            )}
          </section>
        </div>
      )}
    </section>
  );
}
