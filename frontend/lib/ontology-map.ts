import type { Evidence, Named } from "./api";
import type { Fact, Statement } from "./facts";
import type { Change, ResourceVersions, Resources } from "./modeling";

export type Category = Named & {
  definition: string;
  aliases: string[];
  en: string;
  positive?: string[];
  negative?: string[];
  origin?: string;
  ancestors: Named[];
  revision: number;
};
export const dataTypes = {
  string: "字符串",
  integer: "整数",
  decimal: "小数",
  boolean: "布尔值",
  date: "日期",
};
export type Attribute = Named & {
  kind: "data_property";
  class_id: string;
  definition: string;
  datatype: keyof typeof dataTypes;
  unit: string;
  min_count: number;
  max_count: number | null;
  minimum: string;
  maximum: string;
  allowed_values: string[];
  enabled: boolean;
  note: string;
  base: number;
};
export type PublishedAttribute = Attribute & {
  revision: number;
  original_class_id?: string;
};
export type AttributeChange = {
  id: string;
  status: string;
  proposal: Attribute;
};

export function attributeType(p: Attribute) {
  return [dataTypes[p.datatype], p.unit].filter(Boolean).join(" · ");
}
export function attributeRules(p: Attribute) {
  return [
    "基数 " + p.min_count + ".." + (p.max_count ?? "*"),
    p.minimum && "下限 " + p.minimum,
    p.maximum && "上限 " + p.maximum,
    p.allowed_values.length ? "可选值 " + p.allowed_values.join("、") : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
export function classAttributes(
  category: Pick<Category, "id" | "ancestors">,
  properties: PublishedAttribute[],
  changes: AttributeChange[] = [],
) {
  const owners = [category.id, ...category.ancestors.map((a) => a.id)];
  const rows = new Map<
    string,
    { property: Attribute; mark: Mark; change?: AttributeChange }
  >();
  for (const property of properties)
    if (property.enabled) rows.set(property.id, { property, mark: "live" });
  for (const change of changes) {
    const p = change.proposal;
    if (!["pending", "approved"].includes(change.status)) continue;
    const prior = properties.find((x) => x.id === p.id);
    if ((prior?.revision ?? 0) !== p.base) continue;
    if (prior?.enabled && (!p.enabled || !owners.includes(p.class_id))) {
      rows.set(p.id, { property: prior, change, mark: "remove" });
    } else if (p.enabled) {
      rows.set(p.id, {
        property: p,
        change,
        mark: prior?.enabled ? "edit" : "add",
      });
    }
  }
  return [...rows.values()]
    .filter((r) => owners.includes(r.property.class_id))
    .sort(
      (a, b) =>
        owners.indexOf(a.property.class_id) -
        owners.indexOf(b.property.class_id),
    );
}
export type TypeEntry = Named & {
  parent: string;
  status: string;
  definition: string;
  target: string;
  evidence: Evidence[];
};
export type HistoryItem = {
  id: string;
  status: string;
  version: number | null;
  relation?: string;
  task?: string;
  proposal: {
    kind?: string;
    class_id?: string;
    id?: string;
    library?: string;
    concept?: string;
    subject?: string;
    object?: string;
    raw?: string;
    unit?: string;
  };
};
export type SourceModel = {
  classes: Category[];
  data_properties: PublishedAttribute[];
  attributeChanges: AttributeChange[];
  history: HistoryItem[];
  version: number;
  class_revision: number;
};
export type Plan = {
  items: string[];
  task: string;
  method: string;
  dependencies: string[][];
};
export type SetInfo = Named & {
  revision: number;
  plan: Plan;
  status: string;
  note: string;
};
export type SetIndex = {
  sets: SetInfo[];
  items: Change[];
  tasks: (Named & { library: string; version: string })[];
  versions: ResourceVersions;
};
export type Mark = "live" | "add" | "edit" | "remove";
export type Item = Named & {
  kind: "class" | "concept" | "slot" | "predicate" | "parent" | "mapping";
  mark: Mark;
  sourceId?: string;
  targetId?: string;
  description?: string;
  expressions?: string[];
  resource?: string;
  library?: string;
  action?: string;
  old?: string;
  oldExpressions?: string[];
  oldDefinition?: string;
  inverse_id?: string;
  link?: string;
  inactive?: boolean;
  revision?: number;
};
export type Scene = { nodes: Item[]; edges: Item[]; warnings: string[] };
export type Layers = {
  proposed: boolean;
  concepts: boolean;
  pendingTypes: boolean;
  connected: boolean;
};
export const marks = {
  live: "生效",
  add: "拟新增",
  edit: "拟修改",
  remove: "拟移除",
};
export const titles = {
  class: "本体类",
  concept: "词库概念",
  slot: "类型限制",
  predicate: "对象属性",
  parent: "上下位关系",
  mapping: "概念映射",
};
export const bindingKey = (library: string, concept: string) =>
  "b:" + JSON.stringify([library, concept]);
export const classKey = (id: string) => "c:" + id;
export const predicateKey = (id: string) => "p:" + id;
export function resourceKey(p: HistoryItem["proposal"]) {
  if (p.kind === "data_property") return "";
  return p.concept && p.library
    ? bindingKey(p.library, p.concept)
    : p.id
      ? predicateKey(p.id)
      : "";
}
export function nodeRelations(scene: Scene, id: string) {
  const related = scene.edges.filter(
    (e) => e.sourceId === id || e.targetId === id,
  );
  const predicates = related.filter((e) => e.kind === "predicate");
  return {
    predicates,
    outgoing: predicates.filter((e) => e.sourceId === id),
    incoming: predicates.filter((e) => e.targetId === id && e.sourceId !== id),
    hierarchy: related.filter((e) => e.kind === "parent"),
    mappings: related.filter((e) => e.kind === "mapping"),
  };
}
export function normalizeText(s: string) {
  return s.trim().toLowerCase().replace(/\s+/g, " ");
}
export function excerpt(
  statement: Statement,
  quotes: Record<string, { text: string }>,
) {
  const { predicate, subject, object } = statement;
  const unit = predicate.unit || subject.unit;
  const quote = quotes[unit]?.text;
  if (!quote) return "";
  const spans = [subject, predicate, object].filter(
    (s) => s.unit === unit && s.start !== null && s.end !== null,
  );
  if (!spans.length) return "";
  const chars = Array.from(quote),
    start = Math.max(0, Math.min(...spans.map((s) => s.start!)) - 10);
  const end = Math.min(
    chars.length,
    Math.max(...spans.map((s) => s.end!)) + 10,
  );
  return (
    (start ? "…" : "") +
    chars.slice(start, end).join("") +
    (end < chars.length ? "…" : "")
  );
}
export function relevantChanges(
  changes: Change[],
  rows: Fact[],
  direct: string[] = [],
) {
  const ids = new Set(direct);
  for (const c of changes) {
    const p = c.proposal;
    if (
      c.kind === "binding" &&
      p.concept &&
      rows.some(
        (r) =>
          r.library === p.library &&
          [r.entities.subject.concept, r.entities.object.concept].includes(
            p.concept,
          ),
      )
    )
      ids.add(c.id);
  }
  return changes.filter((c) => ids.has(c.id)).map((c) => c.id);
}
export function sourceRows(item: Item, rows: Fact[]) {
  const terms = new Set((item.expressions || []).map(normalizeText));
  return rows.filter((r) => {
    if (item.kind === "predicate")
      return (
        (!!item.resource && r.ontology === item.resource) ||
        (r.located && terms.has(normalizeText(r.statement.predicate.text)))
      );
    const ends = [r.entities.subject, r.entities.object];
    if (item.kind === "concept" || item.kind === "mapping")
      return (
        r.library === item.library &&
        ends.some((e) => e.concept === item.resource)
      );
    return !!item.resource && ends.some((e) => e.type_id === item.resource);
  });
}

// Only IDs cross the hash boundary. The receiving page resolves them against its own domain.
type Carry = {
  ids: string[];
  task?: string;
  method?: string;
  suggestion?: string;
  focus?: string;
};
export function carry(data: Carry) {
  const p = new URLSearchParams();
  for (const k of ["task", "method", "suggestion", "focus"] as const)
    if (data[k]) p.set(k, data[k]!);
  p.set("ids", Array.from(new Set(data.ids)).join(","));
  return "pick?" + p.toString();
}
export function readCarry(value: string, info: SetIndex) {
  if (!value.startsWith("pick?")) return;
  const q = new URLSearchParams(value.slice(5));
  const ids = new Set((q.get("ids") || "").split(",").filter(Boolean));
  const items = info.items.filter((c) => ids.has(c.id));
  const task =
    info.tasks.find((t) => t.id === q.get("task")) ||
    info.tasks.find((t) =>
      items.some((c) => c.proposal.library === t.library),
    ) ||
    info.tasks[0];
  const method = q.get("method") || "";
  return {
    plan: {
      items: items.map((c) => c.id),
      task: task?.id || "",
      method: ["all", "text", "open_ie", "ontology", "table", "rule"].includes(
        method,
      )
        ? method
        : "open_ie",
      dependencies: [],
    } as Plan,
    skipped: ids.size - items.length,
    suggestion: q.get("suggestion") || "",
    focus: q.get("focus") || "",
    missingTask: !!q.get("task") && task?.id !== q.get("task"),
  };
}
export function linkedSets(info: SetIndex, ids: string[]) {
  return info.sets.filter(
    (s) =>
      s.status !== "archived" && s.plan.items.some((id) => ids.includes(id)),
  );
}
export function sameVersions(a: ResourceVersions, b: ResourceVersions) {
  return (
    a.classes === b.classes &&
    a.version === b.version &&
    Object.keys({ ...a.libraries, ...b.libraries }).every(
      (k) => a.libraries[k] === b.libraries[k],
    )
  );
}
// Pending items must resolve by change ID. Only a published record may point
// to its latest resource. A rejected or superseded proposal has no own layer.
export function findItem(items: Item[], key: string, history: HistoryItem[]) {
  const direct = items.find((i) => i.id === key || i.action === key);
  if (direct) return direct;
  const event = history.find((h) => h.id === key);
  if (event?.status === "published")
    return items.find((i) => i.id === resourceKey(event.proposal));
}

export function previewScope(rows: Fact[]) {
  const graph = rows.filter((r) => r.source === "graph");
  const task = graph[0]?.task || rows[0]?.task;
  const methods = new Set(
    graph.filter((r) => r.task === task).map((r) => r.method),
  );
  const method =
    methods.size === 1 &&
    ["open_ie", "rule", "ontology", "table"].includes(graph[0]?.method)
      ? graph[0].method
      : "all";
  return { task, method };
}

// Text matches are only leads for a read-only exercise. They never become provenance.
export function exercise(res: Resources, info: SetIndex, rows: Fact[]) {
  const graph = rows.filter(
    (r) => r.source === "graph" && r.located && r.status !== "rejected",
  );
  const verbs: Item[] = [
    ...Object.values(res.predicates)
      .filter((p) => p.enabled)
      .map((p) => ({
        id: predicateKey(p.id),
        resource: p.id,
        name: p.name,
        expressions: p.expressions,
        kind: "predicate" as const,
        mark: "live" as const,
      })),
    ...info.items
      .filter(
        (c) =>
          !["binding", "data_property"].includes(c.kind) &&
          c.proposal.enabled !== false,
      )
      .map((c) => ({
        id: c.id,
        name: c.name,
        resource: c.proposal.id,
        action: c.id,
        kind: "predicate" as const,
        mark: "add" as const,
        expressions: [
          c.name,
          ...(c.proposal.zh || []),
          ...(c.proposal.en || []),
          c.proposal.raw || "",
        ],
      })),
  ];
  return verbs
    .flatMap((verb) => {
      const groups = new Map<string, Fact[]>();
      for (const r of sourceRows(verb, graph)) {
        const key = JSON.stringify([
          r.task,
          r.method,
          normalizeText(r.statement.predicate.text),
        ]);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key)!.push(r);
      }
      return [...groups.values()].map((selected) => {
        const scope = previewScope(selected);
        const ids = relevantChanges(
          info.items,
          selected,
          verb.action ? [verb.action] : [],
        );
        const support = selected.filter(
          (r) => r.status === "confirmed" || r.status === "corrected",
        ).length;
        return { verb, ids, rows: selected, scope, support };
      });
    })
    .filter((x) => x.rows.length && x.ids.length)
    .sort((a, b) => b.support - a.support || b.rows.length - a.rows.length)[0];
}

const mappingNames: Record<string, string> = {
  class: "对应类",
  type_only: "类型核验",
  subclass: "下位类映射",
  instance: "实例所属类",
  resource: "关联资源",
  none: "解除映射",
};
// Model the visible proposal separately from the server's validated mapping replay.
export function buildScene(
  model: SourceModel,
  res: Resources,
  types: TypeEntry[],
  changes: Change[],
  opts: Layers,
): Scene {
  const nodes = new Map<string, Item>(),
    edges = new Map<string, Item>(),
    warnings: string[] = [];
  const typeIndex = new Map(types.map((t) => [t.id, t]));
  function resolve(id: string) {
    const seen = new Set<string>();
    while (typeIndex.get(id)?.status === "merged" && !seen.has(id)) {
      seen.add(id);
      id = typeIndex.get(id)!.target;
    }
    return id;
  }
  function addClass(
    c: Named & { definition: string; revision?: number },
    mark: Mark,
    parent?: Named,
  ) {
    const id = classKey(c.id);
    nodes.set(id, {
      id,
      kind: "class",
      name: c.name,
      mark,
      resource: c.id,
      description: c.definition,
      revision: c.revision,
    });
    if (parent)
      edges.set("parent:" + id, {
        id: "parent:" + id,
        kind: "parent",
        mark,
        name: "上位类",
        sourceId: id,
        targetId: classKey(parent.id),
        resource: c.id,
      });
  }
  for (const c of model.classes) addClass(c, "live", c.ancestors[0]);
  if (opts.proposed && opts.pendingTypes) {
    for (const c of types)
      if (["pending", "hold"].includes(c.status))
        addClass(c, "add", typeIndex.get(resolve(c.parent)));
  }
  function endpoint(t: string, side: "subject" | "object", mark: Mark) {
    if (t) {
      const key = classKey(resolve(t));
      if (!nodes.has(key)) {
        const name = typeIndex.get(t)?.name || t;
        nodes.set(key, {
          id: key,
          kind: "slot",
          name: name + "（未生效）",
          inactive: true,
          mark,
        });
        warnings.push(name + " 未生效，请核对类型引用");
      }
      return key;
    }
    const key = "any:" + side;
    if (!nodes.has(key))
      nodes.set(key, {
        id: key,
        name: side === "subject" ? "不限主语类型" : "不限宾语类型",
        kind: "slot",
        mark,
        description: "此端没有设置类型限制，不代表一个本体类。",
      });
    return key;
  }
  function verb(
    key: string,
    p: {
      name: string;
      definition?: string;
      subject_type?: string;
      object_type?: string;
      inverse_id?: string;
      revision?: number;
      expressions?: string[];
    },
    mark: Mark,
    action?: string,
  ) {
    const id = predicateKey(key),
      old = edges.get(id);
    edges.set(id, {
      id,
      kind: "predicate",
      name: p.name,
      resource: key,
      mark,
      description: p.definition,
      inverse_id: p.inverse_id,
      revision: p.revision,
      expressions: p.expressions,
      oldExpressions: old?.expressions,
      oldDefinition: old?.description,
      action,
      sourceId: endpoint(p.subject_type || "", "subject", mark),
      targetId: endpoint(p.object_type || "", "object", mark),
      old: old
        ? [
            nodes.get(old.sourceId!)?.name,
            old.name,
            nodes.get(old.targetId!)?.name,
          ].join(" → ")
        : undefined,
    });
  }
  function bind(
    p: {
      concept: string;
      library: string;
      concept_name?: string;
      link: string;
      class_id?: string;
      resource_id?: string;
    },
    mark: Mark,
    action?: string,
  ) {
    const id = bindingKey(p.library, p.concept),
      edgeKey = "map:" + id;
    const prior = edges.get(edgeKey);
    const concept: Item = {
      id,
      name: p.concept_name || p.concept,
      kind: "concept",
      mark,
      library: p.library,
      resource: p.concept,
      action,
      link: p.link,
      description: p.resource_id,
    };
    const before = nodes.get(id);
    if (before)
      concept.old = [
        prior?.name || mappingNames[before.link || ""],
        before.description,
        prior && nodes.get(prior.targetId!)?.name,
      ]
        .filter(Boolean)
        .join(" · ");
    nodes.set(id, concept);
    if (!p.class_id) {
      edges.delete(edgeKey);
      return;
    }
    edges.set(edgeKey, {
      ...concept,
      id: edgeKey,
      name: mappingNames[p.link] || p.link,
      kind: "mapping",
      sourceId: id,
      targetId: endpoint(p.class_id, "object", mark),
    });
  }
  for (const p of Object.values(res.predicates))
    if (p.enabled) verb(p.id, p, "live");
  if (opts.concepts)
    for (const p of res.bindings) if (p.link !== "none") bind(p, "live");
  if (opts.proposed) {
    const grouped = new Map<string, Change[]>();
    for (const c of changes) {
      if (c.kind === "data_property") continue;
      if (!["pending", "approved"].includes(c.status)) continue;
      const key = resourceKey(c.proposal);
      const group = grouped.get(key) || [];
      group.push(c);
      grouped.set(key, group);
    }
    for (const [id, group] of grouped) {
      const c = group[0],
        p = c.proposal;
      if (!id || group.length > 1) {
        warnings.push(c.name + " 有冲突的申请，暂不叠加");
        continue;
      }
      if (c.kind === "binding") {
        if (!opts.concepts || !p.concept || !p.library || !p.link) continue;
        if (p.library_version !== res.versions.libraries[p.library]) {
          warnings.push(c.name + " 的词库已换版，暂不叠加");
          continue;
        }
        const prev = res.bindings.find(
          (b) => b.library === p.library && b.concept === p.concept,
        );
        if ((prev?.revision || 0) !== (p.base || 0)) {
          warnings.push(c.name + " 的映射已修订，暂不叠加");
          continue;
        }
        if (p.link === "none") {
          for (const k of [nodes.get(id), edges.get("map:" + id)])
            if (k) Object.assign(k, { mark: "remove", action: c.id });
        } else
          bind(
            {
              ...p,
              library: p.library,
              concept: p.concept,
              link: p.link,
              concept_name: c.name,
            },
            nodes.has(id) ? "edit" : "add",
            c.id,
          );
      } else if (p.id) {
        const prior = res.predicates[p.id];
        if (
          (p.target && !prior?.enabled) ||
          (p.base !== undefined && (prior?.revision || 0) !== p.base)
        ) {
          warnings.push(c.name + " 的谓词已修订，暂不叠加");
          continue;
        }
        if (p.enabled === false) {
          const edge = edges.get(id);
          if (edge) Object.assign(edge, { mark: "remove", action: c.id });
        } else {
          const expressions = [
            ...new Set([
              ...(p.target ? prior?.expressions || [] : []),
              c.name,
              ...(p.zh || []),
              ...(p.en || []),
              ...(p.raw ? [p.raw] : []),
            ]),
          ];
          verb(
            p.id,
            { ...prior, ...p, name: c.name, expressions },
            prior ? "edit" : "add",
            c.id,
          );
        }
      }
    }
  }
  const valid = [...edges.values()].filter(
    (e) => nodes.has(e.sourceId!) && nodes.has(e.targetId!),
  );
  const connected = new Set(valid.flatMap((e) => [e.sourceId, e.targetId]));
  return {
    nodes: [...nodes.values()].filter(
      (n) => (n.kind !== "slot" && !opts.connected) || connected.has(n.id),
    ),
    edges: valid,
    warnings: [...new Set(warnings)],
  };
}
