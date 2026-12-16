"use client";

import { useState, type ReactNode } from "react";
import {
  Layers,
  ArrowRight,
  Tags,
  Network,
  BookOpenCheck,
  Plus,
  ChevronRight,
} from "lucide-react";
import { Button } from "./ui/button";
import { Badge } from "./ui/badge";
import { Feedback, Pager, Panel, SearchBox, usePages } from "./shared";
import { Evidence, statuses, type Entry } from "./predicate-feedback";
import {
  go,
  message,
  params,
  post,
  stamp,
  useData,
  type Catalog,
  type Library,
  type Named,
  type Notify,
  type Concepts,
  type Concept,
  type Route,
} from "@/lib/api";
import "./ontology.css";
import { Suggestions, RelatedSuggestions } from "./modeling";
import { ChangeSets } from "./change-sets";
import { OntologyGuide, ChangeLinks } from "./ontology-guide";
import { OntologyMap } from "./ontology-map";
import {
  attributeType,
  attributeRules,
  bindingKey,
  classAttributes,
  type Attribute,
  type PublishedAttribute,
  type SourceModel,
} from "@/lib/ontology-map";
import { AttributeEditor, AttributeSummary } from "./ontology-attributes";

type Class = Named & {
  en: string;
  aliases: string[];
  definition: string;
  revision: number;
  ancestors: Named[];
};
type Predicate = Named & {
  definition: string;
  subject_type: string;
  object_type: string;
  inverse_id?: string;
  zh: string[];
  en: string[];
  enabled: boolean;
  revision: number;
};
type Binding = {
  link: "class" | "subclass" | "type_only" | "instance" | "resource" | "none";
  library: string;
  library_version: string;
  concept: string;
  concept_name: string;
  class_id: string;
  resource_id: string;
  revision: number;
};
type ModelChange =
  | Attribute
  | (((Predicate & { kind: "predicate" }) | (Binding & { kind: "binding" })) & {
      base: number;
      note: string;
    });
type Change = Omit<Entry, "proposal" | "task" | "relation"> & {
  proposal: ModelChange;
  returned?: { actor: string; note: string };
};
type Model = {
  version: number;
  class_revision: number;
  classes: Class[];
  predicates: Predicate[];
  data_properties: PublishedAttribute[];
  bindings: Binding[];
  changes: Change[];
  library_version: string;
};
type QueueItem = Entry | Change;
type Props = {
  domain: string;
  route: Route;
  catalog: Catalog;
  library: Library;
  notify: Notify;
};
const links = {
  class: "对应同一本体类",
  subclass: "概念是目标类的下位类",
  type_only: "仅用于抽取时的类型核验",
  instance: "实例所属类",
  resource: "对应资源",
  none: "解除映射",
};
const tabNames = {
  map: "本体图谱",
  classes: "本体类",
  predicates: "对象属性",
  attributes: "数据属性",
  bindings: "概念映射",
  suggestions: "建模建议",
  sets: "变更集与预览",
  review: "审核与发布",
};
const cls = (types: Class[], id: string) =>
  id ? types.find((t) => t.id === id)?.name || "待核 · " + id : "不限类型";
const splitLines = (s: string) =>
  s
    .split(/\r?\n/)
    .map((v) => v.trim())
    .filter(Boolean);
const bindingText = (p: Binding, types: Class[]) =>
  [links[p.link], p.resource_id, p.class_id && cls(types, p.class_id)]
    .filter(Boolean)
    .join(" · ");
const direction = (
  p: Pick<Predicate, "subject_type" | "object_type">,
  types: Class[],
) => cls(types, p.subject_type) + " → " + cls(types, p.object_type);
type Submit = (path: string, body: object) => Promise<void>;
type EditorProps = {
  model: Model;
  submit: Submit;
  busy: boolean;
  error: string;
};
function TypeSelect({
  name,
  label,
  types,
  value,
  required = false,
}: {
  name: string;
  label: string;
  types: Class[];
  value?: string;
  required?: boolean;
}) {
  return (
    <label>
      {label}
      <select name={name} defaultValue={value || ""} required={required}>
        <option value="">{required ? "请选择类" : "不限类型"}</option>
        {value && !types.some((t) => t.id === value) && (
          <option value={value}>待核 · {value}</option>
        )}
        {types.map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function PredicateEditor({
  model,
  submit,
  busy,
  error,
  record,
  subject,
  cancel,
}: EditorProps & { record?: Predicate; subject?: string; cancel: () => void }) {
  const inverse =
    record &&
    model.predicates.find((p) => p.enabled && p.inverse_id === record.id);
  return (
    <Panel
      title={record ? "修订对象属性" : "新增对象属性"}
      icon={<Network size={16} />}
    >
      <form
        className="editor onto-editor"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void submit("/predicates", {
            ...Object.fromEntries(f),
            zh: splitLines(String(f.get("zh"))),
            en: splitLines(String(f.get("en"))),
            enabled: f.get("enabled") !== "off",
            id: record?.id,
            base: record?.revision || 0,
          });
        }}
      >
        <label>
          规范谓词
          <input
            required
            maxLength={80}
            name="name"
            defaultValue={record?.name}
            placeholder="例如，含有成分"
          />
        </label>
        <label>
          定义与方向
          <textarea
            required
            maxLength={1500}
            rows={2}
            name="definition"
            defaultValue={record?.definition}
            placeholder="说明主语和宾语各自的角色及适用范围"
          />
        </label>
        <div className="onto-pair">
          <TypeSelect
            name="subject_type"
            label="主语类型"
            types={model.classes}
            value={record?.subject_type ?? subject}
          />
          <TypeSelect
            name="object_type"
            label="宾语类型"
            types={model.classes}
            value={record?.object_type}
          />
        </div>
        <small>
          类型约束包含下位类。类型不足或冲突时，保留原文并标为待核。
        </small>
        {inverse ? (
          <small>
            「{inverse.name}」已将此属性设为逆属性。如需解除，请在该属性中修订。
          </small>
        ) : (
          <label>
            逆属性（可选）
            <select name="inverse_id" defaultValue={record?.inverse_id || ""}>
              <option value="">未指定</option>
              {model.predicates
                .filter(
                  (p) =>
                    p.enabled &&
                    p.id !== record?.id &&
                    !p.inverse_id &&
                    !model.predicates.some(
                      (q) =>
                        q.enabled &&
                        q.inverse_id === p.id &&
                        q.id !== record?.id,
                    ),
                )
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} · {direction(p, model.classes)}
                  </option>
                ))}
            </select>
            <small>
              选择主宾类型相反的已发布谓词。关联后可双向查看，不自动生成反向事实。
            </small>
          </label>
        )}
        <div className="onto-pair">
          <label>
            中文表达
            <textarea
              name="zh"
              rows={3}
              defaultValue={record?.zh.join("\n")}
              placeholder={"含有\n包含"}
            />
          </label>
          <label>
            英文表达
            <textarea
              name="en"
              rows={3}
              defaultValue={record?.en.join("\n")}
              placeholder={"contains\nis composed of"}
            />
          </label>
        </div>
        <small>每行一条，规范谓词也参与匹配。只填写主宾方向一致的表达。</small>
        {record && (
          <label>
            发布后状态
            <select name="enabled" defaultValue={record.enabled ? "on" : "off"}>
              <option value="on">启用</option>
              <option value="off">停用</option>
            </select>
          </label>
        )}
        <label>
          变更理由
          <input name="note" maxLength={1000} />
        </label>
        {error && <Feedback error={error} />}
        <div className="actions">
          <Button type="submit" disabled={busy}>
            提交审核
          </Button>
          <Button type="button" variant="outline" onClick={cancel}>
            取消
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function PredicateSummary({
  p,
  types,
  predicates,
  proposed = false,
}: {
  p: Predicate;
  types: Class[];
  predicates: Predicate[];
  proposed?: boolean;
}) {
  const inverse = predicates.find(
    (q) => q.id === p.inverse_id || (q.enabled && q.inverse_id === p.id),
  );
  return (
    <>
      <h2 className="lemma">
        {p.name}{" "}
        <Badge variant="secondary">
          {proposed ? "拟" : ""}
          {p.enabled ? "启用" : "停用"}
        </Badge>
      </h2>
      <p>{p.definition || "来自原文反馈，尚未补充定义。"}</p>
      <h4>主语类型 → 宾语类型</h4>
      <p className="onto-path">{direction(p, types)}</p>
      <h4>逆属性</h4>
      <p>{inverse?.name || "未指定"}</p>
      <h4>中文表达</h4>
      <p>{p.zh.join("、") || "未配置"}</p>
      <h4>英文表达</h4>
      <p>{p.en.join(" · ") || "未配置"}</p>
    </>
  );
}

function BindingEditor({
  record,
  model,
  submit,
  busy,
  error,
  library,
  previous,
}: EditorProps & { record: Concept; library: Library; previous?: Binding }) {
  const [link, setLink] = useState<Binding["link"]>(
    previous && previous.link !== "none" ? previous.link : "type_only",
  );
  const pending = model.changes.filter(
    ({ status, proposal: p }) =>
      (status === "pending" || status === "approved") &&
      p.kind === "binding" &&
      p.library === library.id &&
      p.concept === record.id,
  );
  return (
    <Panel title="概念映射" icon={<Tags size={16} />} meta={record.id}>
      <h2 className="lemma">{record.name}</h2>
      <p>{record.definition}</p>
      <p className="muted">词库类型　{record.type}</p>
      <h4>共同指向此概念的写法</h4>
      <p>
        {[record.en, ...record.forms.map((f) => f.text)]
          .filter(Boolean)
          .join("、") || "仅规范名"}
      </p>
      <h4>当前映射</h4>
      <p className="onto-path">
        {previous && previous.link !== "none"
          ? bindingText(previous, model.classes)
          : "未设置显式映射"}
      </p>
      {previous && previous.link !== "none" && (
        <button
          className="text-link"
          onClick={() =>
            go(
              "ontology",
              library.domain,
              "map",
              "",
              bindingKey(library.id, record.id),
            )
          }
        >
          在图上查看生效映射 ↗
        </button>
      )}
      {pending.map((c) => (
        <div key={c.id} className="atlas-carry">
          <button
            className="text-link"
            onClick={() => go("ontology", library.domain, "map", "", c.id)}
          >
            在图上查看拟议映射 ↗
          </button>
          <button
            className="text-link"
            onClick={() => go("ontology", library.domain, "review", "", c.id)}
          >
            {statuses[c.status]} · 查看审核项 ↗
          </button>
        </div>
      ))}
      <form
        className="editor onto-editor"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void submit("/bindings", {
            ...Object.fromEntries(f),
            link,
            library: library.id,
            library_version: model.library_version,
            concept: record.id,
            base: previous?.revision || 0,
          });
        }}
      >
        <label>
          映射方式
          <select
            value={link}
            onChange={(e) => setLink(e.target.value as Binding["link"])}
          >
            {Object.entries(links)
              .filter(
                ([k]) => k !== "none" || (previous && previous.link !== "none"),
              )
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
        </label>
        {link === "resource" && (
          <label>
            资源标识
            <input
              name="resource_id"
              required
              maxLength={300}
              placeholder="本地资源 ID 或 URI"
              defaultValue={previous?.resource_id}
            />
          </label>
        )}
        {link !== "none" && (
          <TypeSelect
            label={link === "resource" ? "资源所属类（可选）" : "目标类"}
            name="class_id"
            value={previous?.class_id}
            types={model.classes}
            required={link !== "resource"}
          />
        )}
        <small>
          {link === "type_only"
            ? "只向抽取提供类型依据，不声明类等价、继承或实例关系。"
            : link === "subclass"
              ? "记录概念在目标类下的语义位置，不自动修改类层级。"
              : link === "none"
                ? "解除后新任务将按词库语义类型判断，原有任务保持原版本。"
                : "同一词库下，概念的所有已确认写法共用映射。多义写法先消歧，再使用映射。"}
        </small>
        <label>
          变更理由
          <input name="note" maxLength={1000} />
        </label>
        {error && <Feedback error={error} />}
        <div className="actions">
          <Button type="submit" disabled={busy}>
            提交映射审核
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function BindingPane({
  library,
  initial,
  revision,
  ...props
}: EditorProps & { library: Library; initial: string; revision: number }) {
  const [query, search] = useState(initial),
    [selected, pick] = useState(initial),
    [linked, filter] = useState(false);
  const pages = usePages(10);
  const { model } = props;
  const result = useData<Concepts>(
    "/libraries/" +
      encodeURIComponent(library.id) +
      "/concepts?" +
      params({
        q: query,
        page: pages.page,
        page_size: pages.size,
        ontology_linked: linked ? "true" : "false",
        version: model.library_version,
      }),
    revision,
  );
  const rows = result.data?.items;
  const current = rows?.find((r) => r.id === selected) || rows?.[0];
  const byId = new Map(model.bindings.map((r) => [r.concept, r]));
  return (
    <div className="split onto-layout">
      <section className="list-pane">
        <div className="toolbar">
          <SearchBox
            hint="搜索规范名、写法或概念编号"
            value={query}
            onChange={(v) => {
              search(v);
              pick("");
              pages.reset();
            }}
          />
          <label className="check-line">
            <input
              type="checkbox"
              checked={linked}
              onChange={(e) => {
                filter(e.target.checked);
                pages.reset();
              }}
            />
            仅已映射
          </label>
        </div>
        {!result.data ? (
          <Feedback error={result.error} />
        ) : (
          <>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>词库概念 · {model.library_version}</th>
                    <th>词库类型</th>
                    <th>已发布映射</th>
                  </tr>
                </thead>
                <tbody>
                  {rows?.map((r) => {
                    const p = byId.get(r.id);
                    return (
                      <tr
                        key={r.id}
                        onClick={() => pick(r.id)}
                        data-selected={r.id === current?.id}
                      >
                        <td>
                          <button
                            className="table-title"
                            onClick={() => pick(r.id)}
                          >
                            {r.name}
                          </button>
                          <small>{r.en || r.id}</small>
                        </td>
                        <td>{r.type}</td>
                        <td>
                          {p && p.link !== "none"
                            ? bindingText(p, model.classes)
                            : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {!current && (
              <Feedback
                text={linked ? "没有匹配的已发布映射。" : "没有匹配的概念。"}
              />
            )}
            <Pager data={result.data} pages={pages} label="概念映射分页" />
          </>
        )}
      </section>
      {current && (
        <BindingEditor
          key={current.id + "/" + revision}
          library={library}
          record={current}
          previous={byId.get(current.id)}
          {...props}
        />
      )}
    </div>
  );
}

function describe(change: QueueItem) {
  if ("task" in change)
    return {
      name: change.proposal.name,
      type: "原文反馈",
      sub: change.proposal.raw + " · " + change.task,
    };
  const p = change.proposal;
  if (p.kind === "data_property")
    return {
      name: p.name,
      type: !p.enabled
        ? "停用数据属性"
        : p.base
          ? "修订数据属性"
          : "新增数据属性",
      sub: attributeType(p) + " · " + attributeRules(p),
    };
  return p.kind === "predicate"
    ? {
        name: p.name,
        type: p.base ? "修订谓词" : "新增谓词",
        sub: [...p.zh, ...p.en].join("、"),
      }
    : {
        name: p.concept_name,
        type: "概念映射",
        sub: links[p.link] + " · " + p.concept,
      };
}

type Row = {
  id: string;
  name: string;
  sub: string;
  middle: string;
  end: string;
  extra?: string;
  state?: string;
};
function IndexList({
  rows,
  select,
  current,
  head,
  hint,
  empty,
  extra,
}: {
  rows: Row[];
  select: (key: string) => void;
  current: string;
  head: string[];
  hint: string;
  empty: string;
  extra?: ReactNode;
}) {
  return (
    <section className="list-pane">
      {extra}
      {!!rows.length ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {head.map((t) => (
                  <th key={t}>{t}</th>
                ))}
                <th aria-label="详情" />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => select(r.id)}
                  data-selected={current === r.id}
                >
                  <td>
                    <button
                      className="table-title"
                      onClick={() => select(r.id)}
                    >
                      {r.name}
                    </button>
                    <small>{r.sub}</small>
                  </td>
                  <td>{r.middle}</td>
                  <td>
                    {r.state ? (
                      <span data-status={r.state} className="onto-state">
                        {r.end}
                      </span>
                    ) : (
                      r.end
                    )}
                  </td>
                  <td>
                    <ChevronRight size={15} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Feedback text={hint ? "没有匹配的记录。" : empty} />
      )}
    </section>
  );
}

function ReviewPane({
  domain,
  entry,
  catalog,
  model,
  handle,
  busy,
  error,
}: {
  domain: string;
  entry: QueueItem;
  catalog: Catalog;
  model: Model;
  handle: Submit;
  busy: boolean;
  error: string;
}) {
  const selected = describe(entry);
  const experts = catalog.members.filter((m) =>
    ["专家", "领域专家"].includes(m.role),
  );
  const person = (id: string | null) =>
    experts.find((x) => x.id === id)?.name || id;
  const manual = "task" in entry ? undefined : entry.proposal;
  const returned =
    "task" in entry
      ? entry.returned_by && {
          actor: entry.returned_by,
          note: entry.return_note,
        }
      : entry.returned;
  const publish = entry.status === "approved";
  return (
    <Panel
      title={selected.type + " · " + statuses[entry.status]}
      icon={<BookOpenCheck size={16} />}
    >
      {"task" in entry && (
        <>
          <h2 className="lemma">{entry.proposal.name}</h2>
          {entry.proposal.definition && <p>{entry.proposal.definition}</p>}
          <p>{direction(entry.proposal, model.classes)}</p>
          <p>
            {entry.proposal.subject} → {entry.proposal.raw} →{" "}
            {entry.proposal.object}
          </p>
          <p>
            {entry.proposal.document} · {entry.proposal.polarity} ·{" "}
            {entry.proposal.modality}
          </p>
          <Evidence entry={entry} />
          <Button variant="link" onClick={() => go("graph-task", entry.task)}>
            查看原任务 {entry.task}
            <ArrowRight size={14} />
          </Button>
        </>
      )}
      {manual?.kind === "predicate" && (
        <PredicateSummary
          p={manual}
          predicates={model.predicates}
          types={model.classes}
          proposed={entry.status !== "published"}
        />
      )}
      {manual?.kind === "data_property" && (
        <AttributeSummary
          property={manual}
          classes={model.classes}
          proposed={entry.status !== "published"}
        />
      )}
      {manual?.kind === "binding" && (
        <>
          <h2 className="lemma">{manual.concept_name}</h2>
          <p>
            {catalog.libraries.find((l) => l.id === manual.library)?.name} ·{" "}
            {manual.library_version} · {manual.concept}
          </p>
          <p className="onto-path">{bindingText(manual, model.classes)}</p>
        </>
      )}
      <h4>变更依据</h4>
      <RelatedSuggestions domain={domain} target={entry.id} />
      {entry.status !== "rejected" && manual?.kind === "data_property" && (
        <button
          className="text-link"
          onClick={() => go("ontology", domain, "map", "", entry.id)}
        >
          在所属类查看 ↗
        </button>
      )}
      {entry.status !== "rejected" && manual?.kind !== "data_property" && (
        <>
          <button
            className="text-link"
            onClick={() => go("ontology", domain, "map", "", entry.id)}
          >
            在图上查看 ↗
          </button>
          <ChangeLinks
            key={entry.id + entry.status}
            domain={domain}
            ids={[entry.id]}
            focus={entry.id}
            task={"task" in entry ? entry.task : undefined}
          />
        </>
      )}
      <p>{entry.proposal.note || "未填写"}</p>
      <p className="muted">
        {stamp(entry.created)}
        {manual?.base ? " · 基于版本 " + manual.base : ""}
      </p>
      {entry.reviewer && (
        <p>
          审核人　{person(entry.reviewer)}　{entry.review_note}
        </p>
      )}
      {entry.publisher && (
        <p>
          发布人　{person(entry.publisher)} · 版本 {entry.version}
        </p>
      )}
      {returned && (
        <p>
          退回人　{person(returned.actor)}　{returned.note}
        </p>
      )}
      {(entry.status === "pending" || publish) && (
        <form
          className="editor onto-editor"
          key={entry.id + entry.status}
          onSubmit={(e) => {
            e.preventDefault();
            const action = (
              e.nativeEvent as SubmitEvent
            ).submitter?.getAttribute("value");
            if (action)
              void handle(
                ("task" in entry
                  ? "/predicate-feedback/"
                  : "/ontology/changes/") + entry.id,
                {
                  ...Object.fromEntries(new FormData(e.currentTarget)),
                  action,
                },
              );
          }}
        >
          <label>
            领域专家
            <select name="expert" required defaultValue="">
              <option value="" disabled>
                请选择领域专家
              </option>
              {experts.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </select>
          </label>
          {!publish && (
            <label>
              审核说明
              <input name="note" maxLength={1000} />
            </label>
          )}
          <small>
            {manual?.kind === "data_property"
              ? "发布后更新所属类和下位类的属性定义，不改写文档取值。"
              : publish
                ? "发布后仅对后续启用相应配置的新任务生效。"
                : "审核通过后仍需显式发布，原断言不会改变。"}
          </small>
          {error && <Feedback error={error} />}
          <div className="actions">
            <Button
              type="submit"
              disabled={busy}
              value={publish ? "publish" : "approve"}
            >
              {publish ? "发布到本领域" : "审核通过"}
            </Button>
            <Button
              type="submit"
              disabled={busy}
              value="reject"
              variant="outline"
            >
              {publish ? "退回变更" : "驳回"}
            </Button>
          </div>
        </form>
      )}
    </Panel>
  );
}

export function Ontology({ domain, route, catalog, library, notify }: Props) {
  const libraries = catalog.libraries.filter((l) => l.domain === domain);
  const lib =
    libraries.find((l) => l.id === route.library) ||
    libraries.find((l) => l.id === library.id) ||
    libraries[0];
  const tab = Object.keys(tabNames).includes(route.form) ? route.form : "map";
  const root = "/domains/" + encodeURIComponent(domain);
  const [rev, reload] = useState(0),
    [query, search] = useState(""),
    [state, filter] = useState("");
  const startClass = route.version?.startsWith("new:")
    ? route.version.slice(4)
    : "";
  const [selected, pick] = useState(route.version || ""),
    [editor, edit] = useState(startClass ? "new" : "");
  const [busy, working] = useState(false),
    [error, fail] = useState("");
  const result = useData<Model>(
    root + "/ontology" + (lib ? "?" + params({ library: lib.id }) : ""),
    rev,
  );
  const facts = useData<{ feedback: Entry[] }>(root + "/predicates", rev);
  const model = result.data;
  function navigate(view: string, libraryId = lib?.id || "", focus = "") {
    go("ontology", domain, view, libraryId, focus);
  }
  async function send(path: string, body: object, proposal: boolean) {
    fail("");
    working(true);
    try {
      const x = await post<{ id?: string; status: string; version?: number }>(
        root + path,
        body,
      );
      notify(
        x.id
          ? "已提交，等待领域专家审核。"
          : x.version
            ? "已发布到领域版本 " + x.version
            : x.status === "approved"
              ? "已审核通过，尚未发布。"
              : "变更已退回。",
      );
      if (proposal && x.id) navigate("review", lib?.id, x.id);
      else reload((r) => r + 1);
    } catch (e) {
      fail(message(e));
    } finally {
      working(false);
    }
  }
  if (!model || !facts.data)
    return <Feedback error={result.error || facts.error} />;
  const {
    classes,
    predicates,
    bindings,
    data_properties: attributes = [],
  } = model;
  const changes: QueueItem[] = [...model.changes, ...facts.data.feedback].sort(
    (a, b) => b.created.localeCompare(a.created),
  );
  const source: SourceModel = {
    classes,
    data_properties: attributes,
    attributeChanges: model.changes.flatMap((c) =>
      c.proposal.kind === "data_property" &&
      ["pending", "approved"].includes(c.status)
        ? [{ id: c.id, status: c.status, proposal: c.proposal }]
        : [],
    ),
    history: changes,
    version: model.version,
    class_revision: model.class_revision,
  };
  const queue = changes.filter(
    (c) => c.status === "approved" || c.status === "pending",
  );
  const count = {
    classes: classes.length,
    predicates: predicates.length,
    attributes: attributes.length,
    bindings: bindings.filter((b) => b.link !== "none").length,
    review: queue.length,
  };
  const matches = query.trim().toLowerCase();
  const all: Row[] =
    tab === "review"
      ? changes.map((c) => {
          const d = describe(c);
          return {
            id: c.id,
            name: d.name,
            sub: d.sub,
            middle: d.type,
            end: statuses[c.status],
            state: c.status,
            extra: c.proposal.note,
          };
        })
      : tab === "attributes"
        ? attributes.map((p) => ({
            id: p.id,
            name: p.name,
            sub: attributeType(p),
            middle: cls(classes, p.class_id),
            end: p.enabled ? "已启用" : "已停用",
            state: p.enabled ? "published" : "rejected",
            extra: p.definition + " " + p.allowed_values.join(" "),
          }))
        : tab === "predicates"
          ? predicates.map((p) => ({
              id: p.id,
              name: p.name,
              sub: p.en.join(" · ") || p.id,
              middle: direction(p, classes),
              end: p.enabled ? "已启用" : "已停用",
              state: p.enabled ? "published" : "rejected",
              extra: p.zh.join(" ") + p.definition,
            }))
          : classes.map((t) => ({
              id: t.id,
              name: t.name,
              sub: t.en || t.id,
              middle: t.ancestors[0]?.name || "—",
              end: t.definition,
              extra: t.aliases.join(" "),
            }));
  const rows = all.filter(
    (r) =>
      (!state || r.state === state) &&
      Object.values(r).join(" ").toLowerCase().includes(matches),
  );
  const current = rows.find((r) => r.id === selected) || rows[0];
  const currentClass = classes.find((t) => t.id === current?.id);
  const classProperties = currentClass
    ? classAttributes(currentClass, attributes)
    : [];
  const predicate = predicates.find((t) => t.id === current?.id);
  const attribute = attributes.find((p) => p.id === current?.id);
  const attributeChange = source.attributeChanges.find(
    (c) => c.proposal.id === attribute?.id,
  );
  const change = changes.find((t) => t.id === current?.id);
  const editing = predicates.find((p) => p.id === editor);
  const settings: EditorProps = {
    model,
    busy,
    error,
    submit: (path, body) => send("/ontology" + path, body, true),
  };
  function choose(id: string) {
    pick(id);
    edit("");
    fail("");
  }
  const titles =
    tab === "review"
      ? ["变更项", "来源", "状态"]
      : tab === "attributes"
        ? ["数据属性", "所属类", "状态"]
        : tab === "predicates"
          ? ["规范谓词", "主语类型 → 宾语类型", "状态"]
          : ["类名称", "上位类", "定义"];
  return (
    <>
      <div className="context">
        <Layers size={15} />
        领域
        <select
          aria-label="当前领域"
          value={domain}
          onChange={(e) => go("ontology", e.target.value, tab)}
        >
          {catalog.domains.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
        {tab === "bindings" && lib && (
          <>
            <ChevronRight size={13} />
            词库
            <select
              aria-label="当前词库"
              value={lib.id}
              onChange={(e) => navigate("bindings", e.target.value)}
            >
              {libraries.map((l) => (
                <option value={l.id} key={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
          </>
        )}
      </div>
      <div className="hero">
        <div>
          <div className="title-row">
            <h1>领域本体</h1>
            <Badge variant="secondary">类修订 {model.class_revision}</Badge>
            <Badge variant="secondary">
              {model.version
                ? "属性与映射 v" + model.version
                : "属性与映射未发布"}
            </Badge>
          </div>
          <p>
            {tab === "map"
              ? "点击类或关系查看原文依据。初次使用可打开建设向导，试算一次映射变化。"
              : tab === "classes"
                ? "已生效的语义类型构成本体类，沿用类型定义与上下位关系。"
                : tab === "predicates"
                  ? "对象属性沿用关系谓词。主宾类型用于匹配，箭头从主语类指向宾语类。"
                  : tab === "attributes"
                    ? "为类及其下位类定义数据类型、取值范围和基数。文档中的具体取值保留在事实中。"
                    : tab === "bindings"
                      ? "按词库概念关联本体类、实例所属类或指定资源。"
                      : tab === "suggestions"
                        ? "从文档证据提出建模建议，核对后转交对应的维护或审核流程。"
                        : tab === "sets"
                          ? "固定原始图谱断言，比较当前已发布配置与所选变更的映射结果。"
                          : "集中处理建模变更和文档反馈。仅已发布的配置供新任务使用。"}
          </p>
        </div>
        <div className="actions">
          <OntologyGuide domain={domain} compact={tab !== "map"} />
          {tab === "map" && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => reload((v) => v + 1)}
            >
              刷新图谱
            </Button>
          )}
          {tab === "suggestions" && (
            <Button onClick={() => go("graph-groups", domain)}>
              <Network />
              从关系聚合选取证据
            </Button>
          )}
          {tab === "sets" && (
            <Button variant="outline" onClick={() => navigate("review")}>
              查看审核队列
            </Button>
          )}
          {tab === "classes" && (
            <Button variant="outline" onClick={() => go("types", domain)}>
              <Tags />
              维护语义类型
            </Button>
          )}
          {(tab === "predicates" || tab === "attributes") && (
            <Button
              onClick={() => {
                edit("new");
                fail("");
              }}
            >
              <Plus />
              {tab === "attributes" ? "新增数据属性" : "新增对象属性"}
            </Button>
          )}
          {tab === "review" && (
            <Button
              variant="outline"
              onClick={() => {
                reload((v) => v + 1);
                fail("");
              }}
            >
              刷新队列
            </Button>
          )}
        </div>
      </div>
      <nav className="tabs onto-tabs" aria-label="本体管理">
        {Object.entries(tabNames).map(([key, name]) => (
          <button
            key={key}
            aria-current={tab === key ? "page" : undefined}
            onClick={() => navigate(key)}
          >
            {name}
            {key in count && (
              <small>
                {count[key as keyof typeof count]}
                {key === "review" ? " 待处理" : ""}
              </small>
            )}
          </button>
        ))}
      </nav>

      {tab === "map" ? (
        <OntologyMap
          domain={domain}
          model={source}
          initial={route.version}
          revision={rev}
          reload={() => reload((v) => v + 1)}
        />
      ) : tab === "suggestions" ? (
        <Suggestions
          history={changes}
          onRefresh={() => reload((v) => v + 1)}
          domain={domain}
          catalog={catalog}
          initial={route.version || ""}
          notify={notify}
        />
      ) : tab === "sets" ? (
        <ChangeSets
          model={source}
          onRefresh={() => reload((v) => v + 1)}
          domain={domain}
          catalog={catalog}
          initial={route.version || ""}
          notify={notify}
        />
      ) : tab === "bindings" ? (
        lib ? (
          <BindingPane
            {...settings}
            library={lib}
            initial={route.version || ""}
            revision={rev}
          />
        ) : (
          <Feedback text="本领域还没有词库。" />
        )
      ) : (
        <div className="split onto-layout">
          <IndexList
            current={editor === "new" ? "" : current?.id || ""}
            head={titles}
            rows={rows}
            select={choose}
            hint={query || state}
            empty={
              tab === "review"
                ? "暂无变更。属性、概念映射和文档反馈都会在这里审核。"
                : tab === "attributes"
                  ? "暂无已发布的数据属性。新建后请前往审核与发布。"
                  : tab === "predicates"
                    ? "还没有已发布的关系谓词。可直接新增，也可从图谱原文提交反馈。"
                    : "暂无已生效的类，请先在语义类型中审核。"
            }
            extra={
              <div className="toolbar">
                <SearchBox
                  value={query}
                  onChange={(v) => {
                    search(v);
                    choose("");
                  }}
                  hint={
                    tab === "classes"
                      ? "搜索类名、别名、定义或编号"
                      : tab === "attributes"
                        ? "搜索数据属性、所属类、单位或定义"
                        : tab === "review"
                          ? "搜索变更项或原文表达"
                          : "搜索谓词或中英文表达"
                  }
                />
                {tab === "review" && (
                  <select
                    aria-label="变更状态"
                    value={state}
                    onChange={(e) => {
                      filter(e.target.value);
                      choose("");
                    }}
                  >
                    <option value="">全部状态</option>
                    {Object.entries(statuses).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            }
          />
          {tab === "classes" && currentClass && (
            <Panel
              title="本体类详情"
              icon={<Layers size={15} />}
              meta={"修订 " + currentClass.revision}
            >
              <h2 className="lemma">{currentClass.name}</h2>
              {currentClass.en && <p className="english">{currentClass.en}</p>}
              <code>{currentClass.id}</code>
              <h4>类层级</h4>
              <p className="onto-path">
                {[...currentClass.ancestors].reverse().map((t) => (
                  <span key={t.id}>{t.name} › </span>
                ))}
                {currentClass.name}
              </p>
              <h4>定义</h4>
              <p>{currentClass.definition}</p>
              <h4>其他名称</h4>
              <p>{currentClass.aliases.join("、") || "暂无"}</p>
              <h4>数据属性</h4>
              {classProperties.length === 0 && <p>暂无已发布的数据属性</p>}
              {classProperties.map(({ property: p }) => (
                <button
                  key={p.id}
                  className="text-link"
                  onClick={() => navigate("attributes", "", p.id)}
                >
                  {p.name} · {attributeType(p)}
                  {p.class_id !== currentClass.id && " · 继承"}　
                </button>
              ))}
              <h4>引用此类的对象属性</h4>
              {predicates.some((p) =>
                [p.subject_type, p.object_type].includes(currentClass.id),
              ) ? (
                predicates
                  .filter((p) =>
                    [p.subject_type, p.object_type].includes(currentClass.id),
                  )
                  .map((p) => (
                    <button
                      className="text-link"
                      key={p.id}
                      onClick={() => navigate("predicates", lib?.id, p.id)}
                    >
                      {p.name}　
                    </button>
                  ))
              ) : (
                <p>暂无直接引用</p>
              )}
              <div className="actions panel-link">
                <Button
                  variant="outline"
                  onClick={() =>
                    go("ontology", domain, "map", "", "c:" + currentClass.id)
                  }
                >
                  在图上查看
                </Button>
                <Button
                  variant="outline"
                  onClick={() => go("types", domain, currentClass.id)}
                >
                  查看类型与证据
                  <ArrowRight />
                </Button>
              </div>
            </Panel>
          )}
          {tab === "attributes" &&
            (editor ? (
              <AttributeEditor
                key={editor}
                classes={classes}
                initialClass={startClass}
                record={attributes.find((p) => p.id === editor)}
                error={error}
                busy={busy}
                submit={(body) => settings.submit("/data-properties", body)}
                cancel={() => {
                  edit("");
                  fail("");
                }}
              />
            ) : attribute ? (
              <Panel
                title="数据属性详情"
                icon={<Tags size={16} />}
                meta={"版本 " + attribute.revision}
              >
                <AttributeSummary property={attribute} classes={classes} />
                {attribute.original_class_id && (
                  <small>
                    原所属类 {attribute.original_class_id} 已合并至当前类。
                  </small>
                )}
                <p>
                  <code>{attribute.id}</code>
                </p>
                <div className="actions">
                  {attributeChange ? (
                    <Button
                      variant="outline"
                      onClick={() => navigate("review", "", attributeChange.id)}
                    >
                      查看待处理变更
                    </Button>
                  ) : (
                    <Button
                      variant="outline"
                      onClick={() => edit(attribute.id)}
                    >
                      修订数据属性
                    </Button>
                  )}
                  <Button
                    variant="link"
                    onClick={() =>
                      navigate("map", "", "c:" + attribute.class_id)
                    }
                  >
                    查看所属类 ↗
                  </Button>
                </div>
                <h4>发布记录与证据</h4>
                {model.changes
                  .filter(
                    (c) =>
                      c.status === "published" &&
                      c.proposal.kind === "data_property" &&
                      c.proposal.id === attribute.id,
                  )
                  .map((c) => (
                    <div key={c.id}>
                      <button
                        className="text-link"
                        onClick={() => navigate("review", "", c.id)}
                      >
                        版本 {c.version} · {stamp(c.created)} ↗
                      </button>
                    </div>
                  ))}
              </Panel>
            ) : (
              <Panel title="如何开始" icon={<Tags size={16} />}>
                <p>
                  选择所属类，填写数据属性名称和类型，例如“有效期 · 整数 ·
                  月”。提交审核并发布后，可在本体图谱的类详情中查看。
                </p>
              </Panel>
            ))}
          {tab === "predicates" &&
            (editor ? (
              <PredicateEditor
                {...settings}
                key={editor}
                record={editing}
                subject={startClass}
                cancel={() => {
                  edit("");
                  fail("");
                }}
              />
            ) : predicate ? (
              <Panel
                title="对象属性详情"
                icon={<Network size={16} />}
                meta={"版本 " + predicate.revision}
              >
                <PredicateSummary
                  p={predicate}
                  types={classes}
                  predicates={predicates}
                />
                <p>
                  <code>{predicate.id}</code>
                </p>
                <Button variant="outline" onClick={() => edit(predicate.id)}>
                  修订对象属性
                </Button>
                {predicate.enabled && (
                  <Button
                    variant="link"
                    onClick={() =>
                      go("ontology", domain, "map", "", "p:" + predicate.id)
                    }
                  >
                    在图上查看 ↗
                  </Button>
                )}
              </Panel>
            ) : (
              <Panel title="如何开始" icon={<Network size={16} />}>
                <p>
                  先定义关系的含义与方向，再录入原文中表达同一含义的中英文短语。
                </p>
                <h4>表达示例</h4>
                <p className="onto-path">产品 → 含有成分 → 原料</p>
                <p>
                  只有在含义稳定时才归一。缺少合适谓词时，仍可使用开放抽取。
                </p>
              </Panel>
            ))}
          {tab === "review" && change && (
            <ReviewPane
              domain={domain}
              entry={change}
              catalog={catalog}
              model={model}
              busy={busy}
              error={error}
              handle={(path, body) => send(path, body, false)}
            />
          )}
        </div>
      )}
    </>
  );
}
