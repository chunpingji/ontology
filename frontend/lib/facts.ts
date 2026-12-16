import type { Catalog, Notify } from "./api";

export type Span = {
  text: string;
  unit: string;
  start: number | null;
  end: number | null;
};
export const roles = ["subject", "predicate", "object"] as const;
export type Role = (typeof roles)[number];
export type Statement = Record<Role, Span> & {
  qualifiers: Span[];
  conditions: Span[];
  polarity: string;
  modality: string;
};
export type Fact = {
  id: string;
  ref: string;
  status: string;
  revision: number;
  source: string;
  task: string;
  name: string;
  digest: string;
  asset: string;
  unit: string;
  corpus_version: string;
  number: number;
  library: string;
  version: string;
  class_revision?: number;
  ontology_version?: number;
  ontology_name?: string;
  ontology?: string | null;
  mapping: string;
  method: string;
  kind: string;
  label: string;
  reason: string;
  statement: Statement;
  evidence_id: string;
  located: boolean;
  entities: Record<
    "subject" | "object",
    { type: string; name?: string; concept?: string; type_id?: string }
  >;
};
type Change = {
  created: string;
  actor: string;
  note: string;
  revision: number;
};
export type Detail = Fact & {
  original: Statement;
  quotes: Record<
    string,
    { code: string; text: string; location: string; historical?: boolean }
  >;
  raw: Record<string, unknown>;
  history: (Change & { action: string; snapshot: Statement })[];
  annotations: (Change & {
    role: string;
    group_name?: string;
    evidence: string;
  })[];
  imported?: {
    actor: string;
    created: string;
    metadata: Record<string, string>;
  };
};
export type Counts = Record<string, number>;
export type Stats = {
  rows: number;
  distinct: number;
  positions: number;
  documents: number;
  families: number;
  tasks: number;
  support_documents: number;
  support_positions: number;
  support_families: number;
  counter_documents: number;
  counter_positions: number;
  counter_families: number;
  classifications: Counts;
  statuses: Counts;
  expressions: Counts;
  contexts: Counts;
  types: Counts;
  methods: Counts;
  mappings: Counts;
};
export type Evidence = {
  id: string;
  rows: string[];
  total_rows: number;
  token: string;
  group: string;
  classification: string;
  conflict: boolean;
  role: string;
  actor: string;
  note: string;
};
export type Group = {
  id: string;
  name: string;
  stats: Stats;
  evidence: string[];
};
export type Board = {
  items: Fact[];
  evidence: Evidence[];
  groups: Group[];
  labels: Record<string, string>;
  stats: Stats;
  options: Record<string, Record<string, string>>;
};
export type Scope = {
  domain: string;
  root: string;
  expert: string;
  catalog: Catalog;
  revision: number;
  notify: Notify;
  refresh: () => void;
  focusFact: (id: string) => void;
};
export const names: Record<string, string> = {
  subject: "主语",
  predicate: "谓词",
  object: "宾语",
  qualifiers: "限定",
  conditions: "条件",
  graph: "图谱断言",
  pending: "抽取待核",
  p1: "P1 提议",
  model: "模型辅助",
  open_ie: "开放抽取",
  table: "表格抽取",
  ontology: "本体引导",
  rule: "规则抽取",
  diagnostic: "待核诊断",
  legacy: "历史记录",
  text: "正文原词",
  header: "表头原文",
  structure: "表格结构归纳",
  unreviewed: "待审核",
  confirmed: "已确认",
  corrected: "已修订",
  rejected: "已驳回",
  reopen: "重新打开",
  mapped: "已映射",
  unmapped: "未映射",
  needs_review: "映射待核",
  support: "支持",
  counter: "反例",
  dispute: "分歧",
  context: "仅作语境",
  neutral: "仅作语境",
  auto: "按审核结果",
  raw: "原文",
  sense: "专家归组",
};
export const pretty = (key: string) => names[key] || key;
export function actor(catalog: Catalog, id: string) {
  return catalog.members.find((m) => m.id === id)?.name || id;
}
export const triple = (v: Statement) =>
  roles.map((k) => v[k].text || "缺" + names[k]).join(" → ");
export const coord = (s: Span) =>
  s.unit +
  (s.start === null ? " · 未定位" : " [" + s.start + ", " + s.end + ")");
export function occurrences(unit: string, text: string, value: string): Span[] {
  const haystack = Array.from(text),
    needle = Array.from(value),
    found: Span[] = [];
  if (!value.trim()) return found;
  for (let i = 0; i <= haystack.length - needle.length; i++) {
    if (
      haystack[i] === needle[0] &&
      needle.every((c, k) => haystack[i + k] === c)
    ) {
      found.push({ unit, text: value, start: i, end: i + needle.length });
    }
  }
  return found;
}
