import test from "node:test";
import assert from "node:assert/strict";
import {
  bindingKey,
  attributeRules,
  attributeType,
  classAttributes,
  nodeRelations,
  buildScene,
  carry,
  excerpt,
  exercise,
  findItem,
  linkedSets,
  readCarry,
  relevantChanges,
  sameVersions,
  sourceRows,
} from "../lib/ontology-map.ts";
import { neighbourhood, place } from "../lib/ontology-layout.ts";

const options = {
  proposed: true,
  concepts: true,
  connected: false,
  pendingTypes: false,
};
const classes = ["甲", "乙", "丙", "孤立"].map((name, i) => ({
  id: String(i),
  name,
  ancestors:
    i === 2
      ? [
          { id: "1", name: "乙" },
          { id: "0", name: "甲" },
        ]
      : [],
}));
const types = [
  ...classes.map((c) => ({ ...c, status: "active" })),
  { id: "M", status: "merged", target: "1" },
  { id: "new", status: "pending", parent: "M", name: "新类" },
];
const model = { classes, history: [], version: 4, class_revision: 10 };
const versions = { version: 4, classes: 10, libraries: { a: "v1", b: "v2" } };
const verb = {
  id: "rel",
  enabled: true,
  subject_type: "0",
  object_type: "M",
  revision: 3,
  name: "产生",
  expressions: ["产生", "引发", "Cause"],
};
const binding = {
  library: "a",
  library_version: "v1",
  concept: "A",
  concept_name: "甲项",
  link: "type_only",
  class_id: "0",
  revision: 4,
};
const res = {
  versions,
  predicates: { rel: verb, off: { ...verb, id: "off", enabled: false } },
  bindings: [
    binding,
    { ...binding, library: "b", library_version: "v2", class_id: "1" },
  ],
};
const change = (id, proposal, kind = "predicate", status = "pending") => ({
  id,
  name: id,
  kind,
  status,
  proposal,
});
const added = change("pending", {
  id: "new",
  name: "新谓词",
  subject_type: "1",
  object_type: "",
  base: 0,
});
const mapping = change(
  "m",
  { ...binding, concept: "B", base: 0, class_id: "M" },
  "binding",
  "approved",
);
const draw = (changes = [], opts = {}) =>
  buildScene(model, res, types, changes, { ...options, ...opts });
const all = (s) => [...s.nodes, ...s.edges];
const get = (s, id) => findItem(all(s), id, []);
const row = (text, overrides = {}) => ({
  source: "graph",
  located: true,
  method: "open_ie",
  task: "T1",
  status: "confirmed",
  library: "a",
  statement: { predicate: { text } },
  entities: { subject: { concept: "B", type_id: "0" }, object: {} },
  ...overrides,
});

test("class sidebar keeps direct predicates, hierarchy and mappings distinct and reuses edge ids", () => {
  const scene = draw([
    added,
    mapping,
    change("loop", { id: "loop", subject_type: "1", object_type: "1" }),
    change("rev", {
      id: "rev",
      subject_type: "1",
      object_type: "0",
      inverse_id: "rel",
    }),
  ]);
  const links = nodeRelations(scene, "c:1");
  assert.deepEqual(
    links.incoming.map((e) => e.id),
    ["p:rel"],
  );
  assert.deepEqual(
    links.outgoing.map((e) => e.id),
    ["p:new", "p:loop", "p:rev"],
  );
  assert.equal(links.predicates.length, 4);
  assert.deepEqual(
    links.hierarchy.map((e) => e.id),
    ["parent:c:2"],
  );
  assert.equal(links.mappings.length, 2);
  assert.equal(links.outgoing[2].inverse_id, "rel");
  assert.equal(get(scene, links.outgoing[0].id), links.outgoing[0]);
  assert.equal(
    nodeRelations(draw([], { concepts: false }), "c:1").mappings.length,
    0,
  );
  assert.equal(nodeRelations(scene, "c:3").predicates.length, 0);
});

test("data properties follow ancestors, remain separate from links and respect publication state", () => {
  const property = {
    kind: "data_property",
    name: "有效期",
    id: "dp1",
    class_id: "0",
    enabled: true,
    revision: 4,
    min_count: 0,
    max_count: 1,
    minimum: "0",
    maximum: "60",
    unit: "月",
    datatype: "integer",
    allowed_values: [],
  };
  const direct = { ...property, class_id: "2", id: "dp2", name: "剂量" };
  const props = [property, direct, { ...direct, id: "off", enabled: false }];
  const additions = [
    change("removal", { ...direct, base: 4, enabled: false }, "data_property"),
    change(
      "new",
      { ...property, id: "dp3", class_id: "1", base: 0 },
      "data_property",
      "approved",
    ),
    change("invalid", { ...property, base: 2 }, "data_property"),
    change(
      "closed",
      { ...direct, id: "rejected", base: 0 },
      "data_property",
      "rejected",
    ),
  ];
  const live = () => classAttributes(classes[2], props);
  assert.deepEqual(
    live().map((r) => r.property.id),
    ["dp2", "dp1"],
  );
  assert.deepEqual(classAttributes(classes[3], props), []);
  const overlay = classAttributes(classes[2], props, additions);
  assert.deepEqual(
    overlay.map((r) => r.mark),
    ["remove", "add", "live"],
  );
  assert.equal(overlay[1].change.id, "new");
  assert.ok(live().every((r) => r.mark === "live"));
  assert.equal(attributeType(property), "整数 · 月");
  assert.equal(attributeRules(property), "基数 0..1 · 下限 0 · 上限 60");
  assert.equal(get(draw(additions), "p:dp1"), undefined);
});

test("live scene keeps disconnected classes, direct parents and library-scoped bindings", () => {
  const live = draw([added, mapping], { proposed: false, pendingTypes: true });
  assert.equal(live.nodes.filter((n) => n.kind === "class").length, 4);
  assert.equal(live.edges.filter((e) => e.kind === "parent").length, 1);
  assert.equal(get(live, "parent:c:2").targetId, "c:1");
  assert.equal(get(live, "p:rel").targetId, "c:1");
  assert.equal(get(live, "p:off"), undefined);
  assert.equal(get(live, "c:new"), undefined);
  assert.equal(get(live, "map:" + bindingKey("a", "A")).targetId, "c:0");
  assert.equal(get(live, "map:" + bindingKey("b", "A")).targetId, "c:1");
  assert.ok(all(live).every((i) => i.mark === "live"));
  assert.equal(get(draw([], { connected: true }), "c:3"), undefined);
});
test("proposals, unrestricted endpoints and provisional classes remain distinct", () => {
  const base = structuredClone({ res, model, types, added, mapping });
  const scene = draw(
    [added, mapping, change("no", { id: "abc" }, "predicate", "rejected")],
    { pendingTypes: true },
  );
  assert.equal(get(scene, "pending").targetId, "any:object");
  assert.equal(get(scene, "any:object").kind, "slot");
  assert.equal(get(scene, "c:new").mark, "add");
  assert.equal(get(scene, "parent:c:new").targetId, "c:1");
  assert.equal(get(scene, "map:" + bindingKey("a", "B")).targetId, "c:1");
  assert.equal(get(scene, "no"), undefined);
  assert.ok(!all(draw([mapping], { concepts: false })).some((i) => i.library));
  assert.deepEqual({ res, model, types, added, mapping }, base);
});
test("proposed replacement, expression and removal preserve the live snapshot", () => {
  const edit = change("edit", {
    ...verb,
    base: 3,
    object_type: "2",
    zh: ["新表达"],
  });
  const remove = change(
    "remove",
    { ...binding, base: 4, link: "none" },
    "binding",
  );
  const scene = draw([edit, remove]);
  assert.equal(get(scene, "edit").mark, "edit");
  assert.equal(get(scene, "edit").targetId, "c:2");
  assert.equal(get(scene, "edit").old, "甲 → 产生 → 乙");
  assert.ok(!get(scene, "edit").expressions.includes("Cause"));
  assert.equal(get(scene, "remove").mark, "remove");
  assert.equal(get(scene, "map:" + bindingKey("a", "A")).mark, "remove");
  const expression = draw([
    change(
      "expr",
      { id: "rel", target: "rel", raw: "促成", base: 3 },
      "expression",
    ),
  ]);
  assert.ok(get(expression, "expr").expressions.includes("Cause"));
  assert.ok(get(expression, "expr").expressions.includes("促成"));
  assert.equal(
    get(draw([change("off", { ...verb, enabled: false, base: 3 })]), "p:rel")
      .mark,
    "remove",
  );
  assert.equal(get(draw(), "p:rel").mark, "live");
  assert.equal(get(draw(), "p:rel").targetId, "c:1");
});
test("version guards and duplicate resources do not silently substitute a live object", () => {
  assert.equal(sameVersions(versions, structuredClone(versions)), true);
  for (const diff of [
    { version: 5 },
    { classes: 9 },
    { libraries: { a: "v1" } },
    { libraries: { a: "v1", b: "v3" } },
  ])
    assert.equal(sameVersions(versions, { ...versions, ...diff }), false);
  const invalid = change("old", { ...verb, base: 2 });
  const snapshot = draw([
    invalid,
    change("wrong", { ...binding, base: 4, library_version: "old" }, "binding"),
    mapping,
    { ...mapping, id: "other" },
  ]);
  assert.equal(snapshot.warnings.length, 3);
  assert.equal(get(snapshot, "p:rel").mark, "live");
  assert.equal(findItem(all(snapshot), "old", [invalid]), undefined);
  assert.equal(
    findItem(all(snapshot), "old", [{ ...invalid, status: "published" }]).id,
    "p:rel",
  );
  assert.equal(
    findItem(all(snapshot), "old", [{ ...invalid, status: "rejected" }]),
    undefined,
  );
  assert.equal(get(snapshot, "m"), undefined);
});
test("handoff resolves against the current domain, removes duplicates, skips retired items and lists live plans", () => {
  const info = {
    items: [mapping, added],
    tasks: [
      { id: "T1", library: "b" },
      { id: "T2", library: "a" },
    ],
    sets: [
      { id: "one", plan: { items: ["m"] }, status: "draft" },
      { id: "two", plan: { items: ["m"] }, status: "archived" },
    ],
  };
  const hash = carry({
    ids: ["m", "m", "foreign"],
    suggestion: "MS-01",
    focus: "p:rel",
    task: "old",
    method: "unsupported",
  });
  const seed = readCarry(hash, info);
  assert.deepEqual(seed.plan, {
    task: "T2",
    method: "open_ie",
    items: ["m"],
    dependencies: [],
  });
  assert.equal(seed.skipped, 1);
  assert.equal(seed.missingTask, true);
  assert.equal(seed.suggestion, "MS-01");
  assert.equal(seed.focus, "p:rel");
  assert.deepEqual(
    linkedSets(info, seed.plan.items).map((s) => s.id),
    ["one"],
  );
  assert.equal(readCarry("CS-1", info), undefined);
  assert.equal(readCarry(hash, { tasks: [], items: [] }).plan.task, "");
});
test("the guide ranks separate raw expressions and tasks, ignoring diagnostics and published items", () => {
  const info = {
    items: [
      mapping,
      {
        ...mapping,
        id: "wrong",
        proposal: { ...mapping.proposal, library: "b" },
      },
    ],
  };
  const rows = [
    row("引发", { method: "rule", status: "unreviewed" }),
    row("产生"),
    row("产生"),
    row("产生", { task: "T2" }),
    row("产生", { source: "diagnostic" }),
    row("产生", { status: "rejected" }),
  ];
  const ex = exercise(res, info, rows);
  assert.deepEqual(ex.ids, ["m"]);
  assert.equal(ex.rows.length, 2);
  assert.deepEqual(ex.scope, { task: "T1", method: "open_ie" });
  assert.equal(ex.verb.mark, "live");
  assert.deepEqual(relevantChanges(info.items, rows, ["published"]), ["m"]);
  assert.equal(exercise(res, { items: [] }, rows), undefined);
  assert.equal(
    exercise(res, info, [row("产生", { located: false })]),
    undefined,
  );
});
test("source lookup respects source keys, mapped predicates and original Unicode offsets", () => {
  const live = draw();
  const a = row(" CAUSE "),
    b = row("n/a", { ontology: "rel" }),
    c = row("产生", { located: false });
  assert.deepEqual(sourceRows(get(live, "p:rel"), [a, b, c]), [a, b]);
  assert.deepEqual(sourceRows(get(live, "c:0"), [a]), [a]);
  assert.deepEqual(sourceRows(get(live, bindingKey("b", "A")), [a]), []);
  const span = { start: 12, end: 14, unit: "P1" };
  const statement = { predicate: span, subject: span, object: span };
  assert.equal(
    excerpt(statement, { P1: { text: "😀😀一二三四五六七八九十引发反应" } }),
    "…一二三四五六七八九十引发反应",
  );
  assert.equal(excerpt(statement, {}), "");
});
test("layout handles loops, opposing predicates, isolated nodes and neighbourhood filtering on narrow displays", () => {
  const scene = draw([
    added,
    mapping,
    change("loop", { id: "L", subject_type: "2", object_type: "2" }),
    change("back", { id: "R", subject_type: "1", object_type: "0" }),
  ]);
  const copy = structuredClone(scene);
  for (const width of [345, 946, 1512]) {
    const { data, scale } = place(scene, width, 485);
    assert.ok(scale > 0 && Number.isFinite(scale));
    const nodes = new Map(data.nodes.map((n) => [n.id, n]));
    assert.equal(nodes.size, scene.nodes.length);
    assert.ok(
      data.links.every((l) => nodes.has(l.source) && nodes.has(l.target)),
    );
    for (const a of data.nodes)
      for (const b of data.nodes)
        if (a !== b)
          assert.ok(
            Math.abs(a.x - b.x) >= (a.w + b.w) / 2 ||
              Math.abs(a.y - b.y) >= (a.h + b.h) / 2,
            a.id + " overlaps " + b.id,
          );
    const positions = data.links
      .filter((l) => ["p:rel", "p:R"].includes(l.id))
      .map(
        (l) =>
          l.bend * Math.sign(nodes.get(l.target).x - nodes.get(l.source).x),
      );
    assert.ok(Math.abs(positions[0] - positions[1]) >= 34);
  }
  assert.deepEqual(scene, copy);
  assert.equal(neighbourhood(scene, get(scene, "c:3")).nodes.length, 1);
  assert.equal(place({ nodes: [], edges: [] }, 390, 420).scale, 1);
});

test("phone comparison keeps both class labels and the concept mapping visible", () => {
  const scene = buildScene(
    { ...model, classes: classes.slice(0, 2) },
    res,
    types,
    [mapping],
    { ...options, connected: true },
  );
  const { data, scale } = place(scene, 338, 323);
  const nodes = new Map(data.nodes.map((n) => [n.id, n]));
  assert.ok(scale > 0.7);
  assert.equal(nodes.get("c:0").x, nodes.get("c:1").x);
  assert.ok(nodes.get("c:0").y < nodes.get("c:1").y);
  assert.ok(data.links.find((e) => e.id === "p:rel").vertical);
  for (const n of data.nodes) {
    assert.ok((Math.abs(n.x) + n.w / 2) * scale <= 169);
    assert.ok((Math.abs(n.y) + n.h / 2) * scale <= 161.5);
  }
});
