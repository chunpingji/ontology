"use client";

import { useEffect, useState } from "react";

export type Named = { id: string; name: string };
export type Library = Named & { domain: string; version: string };
export type Catalog = {
  domains: Named[];
  libraries: Library[];
  tenants: Named[];
  teams: (Named & { tenant: string })[];
  members: (Named & { team: string; role: string })[];
};
export type Evidence = {
  kind: string;
  source: string;
  source_version?: string;
  corpus_version?: string;
  location: string;
  text: string;
  start?: number;
  end?: number;
  url?: string;
  image?: string;
  unit?: string;
  digest?: string;
};
export type Form = {
  text: string;
  language: string;
  type: string;
  evidence: Evidence[];
};
export type DefinitionOrigin = {
  definition: string;
  model: string;
  basis: {
    quote: string;
    source: string;
    domain?: string;
    source_version?: string;
    corpus_version?: string;
    location?: string;
    unit?: string;
    url?: string;
    start: number;
    end: number;
  };
};
export type DefinitionSuggestion = DefinitionOrigin & {
  id: string;
  name: string;
  semantic_type: string;
};
export type Concept = Named & {
  draft?: boolean;
  type_id?: string;
  en: string;
  type: string;
  definition: string;
  definition_origin?: DefinitionOrigin;
  forms: Form[];
  evidence?: Evidence[];
};
export type Paged<T> = {
  items: T[];
  total: number;
  page: number;
  page_size: number;
};
export type Concepts = Paged<Concept> & {
  version: string;
  concept_count: number;
  form_count: number;
};
export type Task = Named & {
  kind: string;
  library: string;
  version: string;
  status: string;
  mode: string;
  created: string;
  finished: string | null;
  error: string | null;
  reused_from: string | null;
  file_count: number;
  completed: number;
  candidate_count: number;
  config: Record<string, unknown>;
};
export type SourceFile = Named & {
  domain?: string;
  number?: number;
  corpus_version?: string;
  digest: string;
  size?: number;
  status?: string;
  error?: string;
};
export type Detail = Task & { documents: SourceFile[] };
export type AiReview = {
  type_context?: TypeContext;
  type_conflict?: string;
  action: "new" | "alias" | "hold";
  concept: string | null;
  version: string;
  model: string;
  created: string;
  occurrence: "clear" | "uncertain";
  comparisons: {
    type?: string;
    id: string;
    name: string;
    draft: boolean;
    exact: boolean;
    decision: "yes" | "no" | "uncertain";
  }[];
};
export type SemanticType = Named & {
  en: string;
  definition: string;
  status: string;
  aliases: string[];
  positive: string[];
  negative: string[];
  origin: string;
  revision: number;
};
export type TypeContext = {
  task: string;
  selected: SemanticType | null;
  manual: boolean;
  ambiguous: boolean;
  conflict: boolean;
  sources: { task: string; label: string; status: string; id: string | null }[];
};
export type Target = Pick<Concept, "id" | "name" | "definition" | "type">;
export type Ownership = {
  status: string;
  concept: string | null;
  target: Target | null;
  correction?: boolean;
};
export type EventInfo = {
  action: string;
  source: string;
  actor: string;
  created: string;
  previous_concept?: string | null;
  previous_status?: string;
};
export type ReviewEvent = EventInfo & {
  revision: number;
  version: string;
  note: string;
  before: Ownership;
  after: Ownership;
  report?: AiReview;
};
export type Candidate = {
  base: string;
  target: Target | null;
  correction: Ownership | null;
  revision: number;
  last_event: EventInfo | null;
  type_context: TypeContext;
  id: string;
  library: string;
  term: string;
  language: string;
  status: string;
  concept: string | null;
  task: string;
  source: string;
  document: string;
  code: string;
  location: string;
  start: number;
  end: number;
  text: string;
  score: number;
  method: string;
  ai_review?: AiReview | null;
  advice: {
    decision?: string;
    probabilities?:
      Record<string, number> | { value: string; probability: number }[];
    basis?: string;
    type?: string;
    algorithm?: string;
    pyate_score?: number;
    standards?: {
      source: string;
      code: string;
      preferred: string;
      edition: string;
    }[];
  };
};
export type Candidates = Paged<Candidate> & {
  pending: number;
  counts: Record<string, number>;
};
export type Versions = {
  current: string;
  items: {
    version: string;
    created: string;
    count: number;
    changed: string[];
  }[];
  draft: Concept[];
};
export type Difference = {
  id: string;
  before: Concept | null;
  after: Concept | null;
};
export type Mention = {
  id: string;
  node: string;
  concept: string | null;
  choices: string[];
  text: string;
  unit: string;
  start: number;
  end: number;
  document: string;
  local_code?: boolean;
  context?: string[];
  role?: string;
  link_reason?: string;
  rejected_choices?: string[];
  reference?: ReferenceSpan;
};
type Fragment = { text: string; start: number; end: number; evidence?: string };
type ReferenceSpan = Fragment & { evidence: string; reason: string };
type Measurement = Fragment & {
  operator: string;
  value: string;
  unit: string;
  scope?: string;
};
type Attribution = {
  evidence: string;
  context?: string[];
  predicate_source?: "text" | "header" | "structure";
  predicate_evidence?: string[];
  predicate_start?: number;
  predicate_end?: number;
  qualifiers?: Fragment[];
  inherited?: boolean;
  reference?: ReferenceSpan;
  measurements?: Measurement[];
};
export type RelationCandidate = Attribution & {
  id: string;
  unit: string;
  stage: string;
  status: "pending" | "accepted" | "excluded";
  reason: string;
  sources: string[];
  subject: Fragment | null;
  predicate: string;
  object: Fragment | null;
  condition?: Fragment & { measurement?: Measurement };
  attempted_subject?: string;
  attempted_object?: string;
  polarity: string | null;
  modality: string | null;
  also_accepted?: boolean;
  relation?: string;
};
export type Relation = Attribution & {
  id: string;
  subject: string;
  predicate: string;
  raw_predicate?: string | null;
  extraction_method?: "rule" | "open_ie" | "table" | "ontology";
  mapping_language?: "zh" | "en";
  mapping_status?: "unmapped" | "mapped" | "needs_review";
  ontology_predicate?: string | null;
  ontology_predicate_name?: string;
  ontology_version?: number | null;
  mapping_reason?: string;
  object: string;
  subject_mention?: string;
  object_mention?: string;
  polarity: string;
  modality: string;
};
export type TableObservation = {
  evidence: string;
  row_headers: string[];
  column_headers: string[];
  reason: string;
};
export type Graph = {
  library: string;
  task: string;
  config: {
    domain?: string;
    ontology_version?: number | null;
    map_predicates?: boolean;
  };
  table_observations?: TableObservation[];
  relation_candidates?: RelationCandidate[];
  nodes: (Named & {
    display_name?: string;
    class_concept?: string | null;
    class_name?: string;
    type: string;
    concept: string | null;
    ontology_binding?: {
      link: "class" | "subclass" | "instance" | "type_only" | "resource";
      class_id: string;
      class_name: string;
      resource_id: string;
      revision: number;
      needs_review: boolean;
    };
  })[];
  mentions: Mention[];
  relations: Relation[];
  evidence: Record<
    string,
    { document: string; unit: string; location: string; text: string }
  >;
  documents: Record<string, { name: string; digest: string }>;
};
export type Route = {
  view: string;
  id: string;
  form: string;
  library?: string;
  version?: string;
  unit?: string;
};
export type Notify = (message: string) => void;

export function go(view: string, ...parts: string[]) {
  window.location.hash = [view, ...parts.map(encodeURIComponent)].join("/");
}
export function corpusLink(domain: string, version: string, unit = "") {
  return "#corpus/" + [domain, version, unit].map(encodeURIComponent).join("/");
}
export function useRoute() {
  const [route, setRoute] = useState<Route>({
    view: "concepts",
    id: "",
    form: "",
  });
  useEffect(() => {
    const read = () => {
      try {
        const [view, id = "", form = "", library = "", version = ""] =
          location.hash.slice(1).split("/");
        setRoute({
          view: view || "concepts",
          id: decodeURIComponent(id),
          form: decodeURIComponent(form),
          library: decodeURIComponent(library),
          unit: view === "corpus" ? decodeURIComponent(library) : undefined,
          version: decodeURIComponent(version),
        });
      } catch {
        setRoute({ view: "concepts", id: "", form: "" });
      }
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  return route;
}
export async function request<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const response = await fetch("/api" + path, {
    cache: "no-store",
    ...options,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "请求失败（HTTP " + response.status + "）",
    );
  }
  return response.json();
}
export function post<T>(path: string, body?: unknown, signal?: AbortSignal) {
  return request<T>(
    path,
    body instanceof FormData
      ? { method: "POST", body, signal }
      : {
          method: "POST",
          signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
}
export function useData<T>(
  path: string | null,
  revision = 0,
  poll = false,
): { data?: T; error?: string } {
  const [state, setState] = useState<{
    path: string;
    data?: T;
    error?: string;
  }>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const data = await request<T>(path, { signal: controller.signal });
        if (!controller.signal.aborted) setState({ path, data });
      } catch (e) {
        if (!controller.signal.aborted) setState({ path, error: message(e) });
      } finally {
        if (poll && !controller.signal.aborted) timer = setTimeout(read, 1800);
      }
    };
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [path, revision, poll]);
  return state && state.path === path ? state : {};
}
export function message(e: unknown) {
  return e instanceof Error ? e.message : "操作失败";
}
export function stamp(iso: string | null) {
  return iso
    ? new Date(iso)
        .toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" })
        .slice(0, 16)
    : "—";
}
export function params(values: Record<string, string | number>) {
  return new URLSearchParams(
    Object.entries(values).map(([key, v]) => [key, String(v)]),
  ).toString();
}
