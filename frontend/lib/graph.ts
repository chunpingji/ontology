import type { Graph, Mention, Relation, RelationCandidate } from "./api";

export type Source = Graph["evidence"][string];
export function bindingLabel(b?: Graph["nodes"][number]["ontology_binding"]) {
  if (!b) return "";
  const type = {
    class: "对应类",
    subclass: "下位类所属上位类",
    type_only: "仅抽取类型核验",
    instance: "实例所属类",
    resource: "对应资源",
  }[b.link];
  return [type, b.resource_id, b.class_name, b.needs_review ? "类待核" : ""]
    .filter(Boolean)
    .join(" ");
}
export type Highlight = {
  start: number;
  end: number;
  role: "subject" | "object" | "predicate" | "cell";
};

// Python offsets count Unicode code points. SuperDoc and JS use UTF-16 offsets.
export function highlights(
  source: Source,
  mentions: Map<string, Mention>,
  relation?: Relation,
  mention?: Mention,
  candidate?: RelationCandidate,
): Highlight[] {
  const marks: Highlight[] = [];
  const chars = Array.from(source.text);
  function add(start: number, end: number, role: Highlight["role"]) {
    if (start < 0 || end <= start || end > chars.length) return;
    marks.push({
      start: chars.slice(0, start).join("").length,
      end: chars.slice(0, end).join("").length,
      role,
    });
  }
  function argument(m: Mention | undefined, role: Highlight["role"]) {
    if (m && m.document === source.document && m.unit === source.unit)
      add(m.start, m.end, role);
  }
  const entry = relation ?? candidate;
  const key = source.document + "/" + source.unit;
  if (entry) {
    if (candidate) {
      for (const role of ["subject", "object"] as const) {
        const span = candidate[role];
        if (span && (span.evidence ?? candidate.evidence) === key)
          add(span.start, span.end, role);
      }
    } else if (relation) {
      argument(mentions.get(relation.subject_mention || ""), "subject");
      argument(mentions.get(relation.object_mention || ""), "object");
    }
    if (
      entry.evidence === key &&
      entry.predicate_start != null &&
      entry.predicate_end != null
    )
      add(entry.predicate_start, entry.predicate_end, "predicate");
    else if (entry.predicate_evidence?.includes(key))
      add(0, chars.length, "predicate");
    if (candidate?.condition && key === entry.evidence) {
      const { start, end } = candidate.condition;
      const subject = candidate.subject;
      if (end <= (entry.predicate_start ?? 0)) {
        if (subject && subject.start < end && subject.end > start) {
          add(start, subject.start, "cell");
          add(subject.end, end, "cell");
        } else add(start, end, "cell");
      }
    }
  } else argument(mention, "subject");
  const anchor = (entry ?? mention)?.reference;
  if (anchor?.evidence === key) {
    const start = chars.slice(0, anchor.start).join("").length;
    const end = chars.slice(0, anchor.end).join("").length;
    if (
      !marks.some((m) => m.role === "subject" && m.start < end && start < m.end)
    )
      add(anchor.start, anchor.end, "subject");
  }
  if (!marks.length && source.unit.startsWith("T"))
    add(0, chars.length, "cell");
  return marks.sort((a, b) => a.start - b.start);
}

export function sourceUrl(library: string, id: string) {
  return (
    "/api/libraries/" +
    encodeURIComponent(library) +
    "/documents/" +
    encodeURIComponent(id) +
    "/source"
  );
}
