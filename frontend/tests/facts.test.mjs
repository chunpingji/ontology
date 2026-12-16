import test from "node:test";
import assert from "node:assert/strict";
import { occurrences, coord, triple } from "../lib/facts.ts";
import { matches, quantityHint } from "../lib/modeling.ts";
import { bindingLabel } from "../lib/graph.ts";

test("only consistent numeric evidence offers a data property hint without promoting a sample value", () => {
  const row = (text, overrides = {}) => ({
    located: true,
    statement: { object: { text } },
    ...overrides,
  });
  assert.deepEqual(quantityHint([row("5 mg/mL"), row("0.3 mg/mL")]), {
    datatype: "decimal",
    unit: "mg/mL",
  });
  assert.deepEqual(
    quantityHint([row("24", { located: false, method: "table" })]),
    { datatype: "integer", unit: "" },
  );
  assert.equal(quantityHint([row("24 月"), row("1 年")]), undefined);
  assert.equal(quantityHint([row("3 天", { status: "rejected" })]), undefined);
  assert.equal(quantityHint([row("12345")]), undefined);
  assert.equal(quantityHint([row("制剂A")]), undefined);
});

test("repeated and overlapping spans use source code points, including non-BMP text", () => {
  const matches = occurrences("P1", "🐈耳螨耳螨耳", "耳螨耳");
  assert.deepEqual(matches.map(coord), ["P1 [1, 4)", "P1 [3, 6)"]);
  assert.deepEqual(occurrences("P1", "猫 猫", " "), []);
  assert.deepEqual(occurrences("P1", "猫", "犬"), []);
});

test("a missing subject stays visible and never takes the object position", () => {
  assert.equal(
    triple({
      subject: { text: "" },
      predicate: { text: "发现" },
      object: { text: "肿瘤" },
    }),
    "缺主语 → 发现 → 肿瘤",
  );
});

test("suggestions match textual predicates, active resources and library-scoped concept IDs", () => {
  const row = {
    library: "research",
    located: true,
    entities: { subject: { concept: "C1" }, object: {} },
    statement: {
      subject: { text: "原料" },
      object: { text: "产品" },
      predicate: { text: " Contains " },
    },
  };
  const resources = {
    existing: {
      p: { name: "组成", proposal: { en: ["contains"] } },
      m: { name: "甲", proposal: { library: "research", concept: "C1" } },
      other: { name: "乙", proposal: { library: "other", concept: "C1" } },
    },
    predicates: { p: { name: "包含", expressions: ["contains"] } },
    types: [{ name: "原料" }],
    items: [
      { status: "draft", fields: { name: "组成" } },
      { status: "closed", fields: { name: "组成" } },
    ],
  };
  const hits = matches(
    resources,
    [row, { ...row, library: "other", entities: { subject: {}, object: {} } }],
    "组成",
  );
  assert.deepEqual(
    hits.existing.map((e) => e.name),
    ["组成", "甲"],
  );
  assert.equal(hits.published.length, 1);
  assert.equal(hits.classes.length, 1);
  assert.equal(hits.drafts.length, 1);
  assert.deepEqual(
    matches(resources, [{ ...row, located: false }], "").published,
    [],
  );
});

test("type checks and subclass membership have distinct graph labels", () => {
  assert.equal(
    bindingLabel({ link: "type_only", class_name: "产品" }),
    "仅抽取类型核验 产品",
  );
  assert.equal(
    bindingLabel({ link: "subclass", class_name: "产品" }),
    "下位类所属上位类 产品",
  );
  assert.equal(
    bindingLabel({ link: "class", class_name: "产品" }),
    "对应类 产品",
  );
});
