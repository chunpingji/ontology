import type { Catalog, Named, Notify } from "./api";
import type { Fact, Statement, Stats } from "./facts";
import type { Attribute, PublishedAttribute } from "./ontology-map";

export type GovernanceProps = {
  domain: string;
  catalog: Catalog;
  initial: string;
  notify: Notify;
};
export const kinds: Record<string, string> = {
  existing: "关联已有待审项",
  fact: "仅保留文档事实",
  concept: "新增词库概念",
  alias: "补充概念写法",
  binding: "概念映射",
  class: "新增本体类",
  parent: "修订类定义或上位关系",
  predicate: "新增关系谓词",
  data_property: "新增数据属性",
  expression: "补充谓词表达",
  scope: "调整谓词主宾范围",
};
export const links: Record<string, string> = {
  type_only: "仅抽取类型核验",
  class: "对应同一本体类",
  subclass: "目标类的下位类",
  instance: "实例所属类",
  resource: "关联外部资源",
  none: "解除映射",
};
export const states: Record<string, string> = {
  draft: "草稿",
  submitted: "待核对",
  transferred: "已转交",
  rejected: "已驳回",
  closed: "已结束",
  merged: "已合并",
  pending: "待审核",
  approved: "待发布",
  hold: "保留待核",
  archived: "已归档",
};
export type Fields = {
  kind: string;
  name: string;
  definition: string;
  reason: string;
  context: string;
  target: string;
  subject_type: string;
  object_type: string;
  datatype?: Attribute["datatype"];
  unit?: string;
  class_id: string;
  link: string;
  resource_id: string;
  parent: string;
  library: string;
  concept: string;
  zh: string[];
  en: string[];
};
export type Change = Named & {
  kind: string;
  status: string;
  source: string;
  proposal: Partial<Fields> & {
    id?: string;
    raw?: string;
    enabled?: boolean;
    base?: number;
    concept_name?: string;
    library_version?: string;
  };
};
export type ResourceVersions = {
  version: number;
  classes: number;
  libraries: Record<string, string>;
};
export type Summary = {
  id: string;
  revision: number;
  status: string;
  fields: Fields;
  groups: string[];
  count: number;
  support: number;
  counter: number;
  actor: string;
  created: string;
  note: string;
  action: string;
  destination?: { kind: string; id: string; library?: string };
};
export type Resources = {
  base: string;
  versions: ResourceVersions;
  items: Summary[];
  existing: Record<string, Change>;
  types: (Named & {
    parent: string;
    en?: string;
    aliases?: string[];
    definition: string;
    revision: number;
  })[];
  bindings: {
    library: string;
    concept: string;
    concept_name: string;
    revision: number;
    resource_id: string;
    link: string;
    class_id: string;
  }[];
  data_properties: PublishedAttribute[];
  predicates: Record<
    string,
    Named & {
      enabled: boolean;
      revision: number;
      definition: string;
      expressions: string[];
      subject_type: string;
      object_type: string;
      inverse_id?: string;
    }
  >;
};
export type Citation = {
  id: string;
  classification: string;
  name: string;
  note: string;
  rows: (Fact & {
    original: Statement;
    quotes: Record<string, { text: string }>;
  })[];
};
export type Suggestion = Summary & {
  basis: {
    version: number;
    classes: number;
    library?: string;
    concept_name?: string;
    existing?: Change;
    type?: { revision: number; parent: string; definition: string };
    predicate?: Named & { subject_type: string; object_type: string };
  };
  citations: Citation[];
  stats: Stats;
  stale: boolean;
  history: Summary[];
  latest_citations?: Citation[];
  evidence_base?: string;
  evidence_error?: string;
};
export const normalize = (s: string) =>
  s.normalize("NFKC").toLowerCase().trim().replace(/\s+/g, " ");

// A hint for the expert only. Do not infer a class constraint from sample values.
export function quantityHint(rows: Fact[]) {
  if (!rows.length) return;
  const units = new Set<string>();
  let decimal = false;
  for (const r of rows) {
    if (r.status === "rejected" || (!r.located && r.method !== "table")) return;
    const match = r.statement.object.text
      .trim()
      .match(
        /^[-+]?\d+(\.\d+)?\s*(%|％|年|个月|月|天|日|小时|分钟|秒|周|毫克|千克|克|毫升|升|[μµnumk]?[gGLl](?:\/[μµmk]?[gGLl])?|h|min|s|℃|°C)?$/u,
      );
    if (!match || (!match[2] && r.method !== "table")) return;
    units.add(match[2] || "");
    if (match[1]) decimal = true;
  }
  if (units.size !== 1) return;
  return { datatype: decimal ? "decimal" : "integer", unit: [...units][0] };
}

export function matches(resources: Resources, rows: Fact[], name: string) {
  const words = new Set(
    [
      name,
      ...rows.flatMap((r) => [
        r.statement.subject.text,
        r.statement.object.text,
        ...(r.located ? [r.statement.predicate.text] : []),
      ]),
    ]
      .map(normalize)
      .filter(Boolean),
  );
  const hit = (s?: string) => !!s && words.has(normalize(s));
  const existing = Object.values(resources.existing).filter(
    (r) =>
      hit(r.name) ||
      hit(r.proposal.raw) ||
      (r.proposal.concept &&
        rows.some(
          (row) =>
            row.library === r.proposal.library &&
            [
              row.entities.subject.concept,
              row.entities.object.concept,
            ].includes(r.proposal.concept),
        )) ||
      [...(r.proposal.zh || []), ...(r.proposal.en || [])].some(hit),
  );
  const published = Object.values(resources.predicates).filter(
    (p) => p.expressions.some(hit) || hit(p.name),
  );
  const drafts = resources.items.filter(
    (r) => r.status === "draft" && hit(r.fields.name),
  );
  const classes = resources.types.filter(
    (t) => hit(t.name) || hit(t.en) || t.aliases?.some(hit),
  );
  return { existing, published, drafts, classes };
}
