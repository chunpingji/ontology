import test from "node:test";
import assert from "node:assert/strict";
import { bindingLabel, highlights, sourceUrl } from "../lib/graph.ts";

test("resource, class and instance bindings keep distinct meanings", () => {
  const b = {
    link: "resource",
    resource_id: "urn:test:sample",
    class_name: "产品",
    needs_review: false,
  };
  assert.equal(bindingLabel(b), "对应资源 urn:test:sample 产品");
  assert.equal(
    bindingLabel({ ...b, resource_id: "", link: "instance" }),
    "实例所属类 产品",
  );
  assert.equal(
    bindingLabel({ ...b, resource_id: "", link: "class" }),
    "对应类 产品",
  );
});

test("missing historical bindings stay empty and inactive classes need review", () => {
  assert.equal(bindingLabel(), "");
  assert.equal(
    bindingLabel({ link: "instance", class_name: "", needs_review: true }),
    "实例所属类 类待核",
  );
});

const source = {
  document: "A",
  unit: "P33",
  text: "🐈虱病，体外寄生虫病包括虱病",
};
const mentions = new Map([
  ["s", { ...source, start: 4, end: 10, text: "体外寄生虫病" }],
  ["o", { ...source, start: 12, end: 14, text: "虱病" }],
]);
const relation = {
  evidence: "A/P33",
  subject_mention: "s",
  object_mention: "o",
  predicate_start: 10,
  predicate_end: 12,
};

test("a document reference keeps the referring span and locates its name across paragraphs", () => {
  const ref = { evidence: "A/P34", text: "EF滴剂", start: 5, end: 9 };
  const linked = { ...relation, reference: ref };
  assert.deepEqual(highlights({ document: "A", unit: "P34", text: "通用名称：EF滴剂" }, mentions, linked),
    [{ start: 5, end: 9, role: "subject" }]);
  assert.deepEqual(highlights(source, mentions, linked), highlights(source, mentions, relation));
  assert.deepEqual(highlights(source, mentions, { ...relation, reference: { ...ref, evidence: "A/P33", start: 3, end: 10 } }),
    highlights(source, mentions, relation));
});

test("convert Python offsets to UTF-16 and locate the correct repeated mention", () => {
  const marks = highlights(source, mentions, relation);
  assert.deepEqual(
    marks.map((m) => [m.role, m.start, source.text.slice(m.start, m.end)]),
    [
      ["subject", 5, "体外寄生虫病"],
      ["predicate", 11, "包括"],
      ["object", 13, "虱病"],
    ],
  );
});

test("never apply a mention or predicate to the wrong document or paragraph", () => {
  for (const target of [
    { ...source, document: "B" },
    { ...source, unit: "P34" },
  ]) {
    assert.deepEqual(highlights(target, mentions, relation), []);
  }
  assert.deepEqual(
    highlights(source, mentions, undefined, { ...mentions.get("s"), end: 88 }),
    [],
  );
});

test("historical relations without predicate offsets keep their arguments", () => {
  const legacy = {
    ...relation,
    predicate_start: undefined,
    predicate_end: undefined,
  };
  assert.deepEqual(
    highlights(source, mentions, legacy).map((m) => m.role),
    ["subject", "object"],
  );
});

test("a comparison cell is highlighted as evidence without inventing a triple", () => {
  const cell = { document: "A", unit: "T6R7C2", text: "√" };
  assert.deepEqual(highlights(cell, mentions), [
    { role: "cell", start: 0, end: 1 },
  ]);
});

test("document downloads use an encoded, same-origin URL", () => {
  assert.equal(
    sourceUrl("a/b", "f?#"),
    "/api/libraries/a%2Fb/documents/f%3F%23/source",
  );
});

test("pending observations keep missing arguments empty and highlight the predicate", () => {
  const s = { document: "doc", unit: "P126", text: "未出现死亡现象" };
  const candidate = {
    subject: null,
    object: { start: 3, end: 7 },
    evidence: "doc/P126",
    predicate_start: 1,
    predicate_end: 3,
  };
  assert.deepEqual(highlights(s, mentions, undefined, undefined, candidate), [
    { role: "predicate", start: 1, end: 3 },
    { role: "object", start: 3, end: 7 },
  ]);
});

test("condition spans do not repaint the subject or leak to other paragraphs", () => {
  const s = { document: "doc", unit: "P2", text: "剂量超过5mg，会引起变化" };
  const candidate = {
    subject: { start: 0, end: 2 },
    object: { start: 11, end: 13 },
    evidence: "doc/P2",
    predicate_start: 9,
    predicate_end: 11,
    condition: { start: 0, end: 7 },
  };
  assert.deepEqual(
    highlights(s, mentions, undefined, undefined, candidate).map((m) =>
      s.text.slice(m.start, m.end),
    ),
    ["剂量", "超过5mg", "引起", "变化"],
  );
  assert.deepEqual(
    highlights({ ...s, unit: "P1" }, mentions, undefined, undefined, candidate),
    [],
  );
});

test("table candidates resolve each header and argument in its own cell", () => {
  const c = {
    subject: { start: 0, end: 1, evidence: "A/T5R2C2" },
    object: { start: 0, end: 3, evidence: "A/T5R2C1" },
    predicate_evidence: ["A/T5R1C1"],
    evidence: "A/T5R2C1",
  };
  for (const [unit, text, role] of [
    ["T5R2C2", "A", "subject"],
    ["T5R1C1", "分类", "predicate"],
    ["T5R2C1", "ZL类", "object"],
  ]) {
    assert.deepEqual(
      highlights(
        { document: "A", unit, text },
        mentions,
        undefined,
        undefined,
        c,
      ),
      [{ role, start: 0, end: text.length }],
    );
  }
});
