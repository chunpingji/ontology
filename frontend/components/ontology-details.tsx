"use client";
import { useState } from "react";
import {
  ArrowUpRight,
  ChevronRight,
  FileText,
  GitBranch,
  Network,
} from "lucide-react";
import { go, corpusLink, useData, type Evidence } from "@/lib/api";
import { pretty, triple, type Board, type Fact } from "@/lib/facts";
import {
  links,
  type Resources,
  type Suggestion,
  type Summary,
} from "@/lib/modeling";
import {
  excerpt,
  normalizeText,
  sourceRows,
  marks,
  titles,
  resourceKey,
  classKey,
  attributeRules,
  attributeType,
  classAttributes,
  nodeRelations,
  type Item,
  type SourceModel,
  type Scene,
  type SetIndex,
} from "@/lib/ontology-map";
import { Button } from "./ui/button";
import { Feedback } from "./shared";
import { ChangeLinks } from "./ontology-guide";
type BoardResult = { data?: Board; error?: string };

function ExpressionDiff({
  before,
  after,
}: {
  before: string[];
  after: string[];
}) {
  const difference = (a: string[], b: string[]) => {
    const keys = new Set(b.map(normalizeText));
    return a.filter((s) => !keys.has(normalizeText(s)));
  };
  const added = difference(after, before),
    removed = difference(before, after);
  return (
    <>
      {!!added.length && <small>拟新增表达　{added.join("、")}</small>}
      {!!removed.length && <small>拟移除表达　{removed.join("、")}</small>}
    </>
  );
}

function FactSource({ r, domain }: { r: Fact; domain: string }) {
  return (
    <button
      className="atlas-source"
      onClick={() => go("graph-review", domain, r.task, r.id)}
    >
      <span>
        {triple(r.statement)}
        <ArrowUpRight size={14} />
      </span>
      <small>
        {r.task} · {r.unit} · {pretty(r.status)} · {r.statement.polarity} ·{" "}
        {r.statement.modality}
      </small>
    </button>
  );
}

function SuggestionSources({ s, domain }: { s: Summary; domain: string }) {
  const { data, error } = useData<Suggestion>(
    "/domains/" + encodeURIComponent(domain) + "/modeling/" + s.id,
  );
  const rows = data?.citations.flatMap((c) => c.rows) || [];
  const quotes = new Map<string, string>();
  for (const row of rows.slice(0, 3)) {
    const p = row.statement.predicate;
    const key = JSON.stringify([
      row.digest || row.name,
      p.unit || row.unit,
      p.start,
      p.end,
    ]);
    const snippet = excerpt(row.statement, row.quotes);
    if (snippet.length > (quotes.get(key)?.length || 0))
      quotes.set(key, snippet);
  }
  return (
    <div className="atlas-proof">
      <button
        className="text-link"
        onClick={() => go("ontology", domain, "suggestions", "", s.id)}
      >
        建模建议 · {s.count} 条证据 · 支持 {s.support} ↗
      </button>
      <p>{s.fields.reason}</p>
      {data?.stale && (
        <strong className="atlas-amber">来源已变化，需重新核对</strong>
      )}
      {error && <p className="error">{error}</p>}
      {[...quotes].map(([key, q]) => (
        <blockquote key={key}>{q}</blockquote>
      ))}
      {rows.slice(0, 3).map((r) => (
        <FactSource key={r.id} r={r} domain={domain} />
      ))}
      {rows.length > 3 && (
        <button
          className="text-link"
          onClick={() => go("ontology", domain, "suggestions", "", s.id)}
        >
          查看全部 {rows.length} 行
        </button>
      )}
    </div>
  );
}

function ClassProof({ domain, id }: { domain: string; id: string }) {
  const { data, error } = useData<{
    item: { evidence: Evidence[] };
    occurrences: Evidence[];
  }>(
    "/domains/" +
      encodeURIComponent(domain) +
      "/types/" +
      encodeURIComponent(id),
  );
  if (!data) return <Feedback error={error} />;
  const items = [...data.item.evidence, ...data.occurrences];
  return (
    <>
      <h4>类型原文 · {items.length}</h4>
      {items.slice(0, 2).map((q, i) => (
        <div className="atlas-proof" key={i}>
          <p>{q.text}</p>
          {q.corpus_version ? (
            <a
              className="text-link"
              href={corpusLink(domain, q.corpus_version, q.unit)}
            >
              {q.unit} · 查看语料 ↗
            </a>
          ) : (
            <small>
              {q.unit} {q.source}
            </small>
          )}
        </div>
      ))}
      {!items.length && (
        <small>暂无类型原文，可在语义类型中核对定义和来源。</small>
      )}
      <button className="text-link" onClick={() => go("types", domain, id)}>
        查看类型与证据 ↗
      </button>
    </>
  );
}

function NodeDetails({
  domain,
  node,
  scene,
  model,
  select,
  embedded,
  proposed,
  concepts,
  showConcepts,
}: {
  domain: string;
  node: Item;
  scene: Scene;
  model: SourceModel;
  select: (id: string) => void;
  embedded: boolean;
  proposed: boolean;
  concepts: boolean;
  showConcepts: () => void;
}) {
  const isClass = node.kind === "class";
  const category = isClass
    ? model.classes.find((c) => c.id === node.resource)
    : undefined;
  const { predicates, outgoing, incoming, hierarchy, mappings } = nodeRelations(
    scene,
    node.id,
  );
  const byId = (id?: string) => scene.nodes.find((n) => n.id === id);
  const properties = category
    ? classAttributes(
        category,
        model.data_properties,
        proposed && !embedded ? model.attributeChanges : [],
      )
    : [];
  const canCreate = !!category && !embedded && node.mark === "live";
  function create(tab: string) {
    go("ontology", domain, tab, "", "new:" + node.resource);
  }
  function relation(edge: Item) {
    const out = edge.sourceId === node.id;
    const other = byId(out ? edge.targetId : edge.sourceId);
    const text =
      edge.kind === "parent"
        ? (out ? "上位类 · " : "下位类 · ") + other?.name
        : edge.kind === "mapping"
          ? other?.name + " · " + edge.name + " · " + edge.library
          : out
            ? edge.name + " → " + other?.name
            : other?.name + " → " + edge.name + " → " + node.name;
    return (
      <button
        className="atlas-neighbour"
        key={edge.id}
        onClick={() => select(edge.id)}
      >
        <span>
          {text}
          {edge.sourceId === edge.targetId && "（自身）"}
        </span>
        {edge.mark !== "live" && (
          <span className="atlas-tag" data-mark={edge.mark}>
            {marks[edge.mark]}
          </span>
        )}
        <ChevronRight size={14} />
      </button>
    );
  }
  return (
    <>
      {category && (
        <details className="atlas-metadata">
          <summary>基本信息 · {category.en || category.id}</summary>
          <small>编号　{category.id}</small>
          <small>其他名称　{category.aliases.join("、") || "暂无"}</small>
          {!!category.positive?.length && (
            <small>正例　{category.positive.join("、")}</small>
          )}
          {!!category.negative?.length && (
            <small>反例　{category.negative.join("、")}</small>
          )}
          {category.origin && <small>来源　{category.origin}</small>}
        </details>
      )}
      {isClass && (
        <>
          <h4>
            数据属性 · {properties.length}
            {canCreate && (
              <button
                className="text-link"
                aria-label="新增数据属性"
                onClick={() => create("attributes")}
              >
                ＋ 新增
              </button>
            )}
          </h4>
          {!properties.length && (
            <small>
              {category ? "暂无数据属性" : "类生效后可配置数据属性"}
            </small>
          )}
          {properties.map(({ property: p, mark, change }) => {
            const owner = model.classes.find((c) => c.id === p.class_id);
            const origin = model.history.find(
              (h) =>
                h.status === "published" &&
                h.proposal.kind === "data_property" &&
                h.proposal.id === p.id,
            );
            return (
              <details key={p.id} className="atlas-property">
                <summary>
                  <strong>{p.name}</strong>　{attributeType(p)}
                  {mark !== "live" && (
                    <span className="atlas-tag" data-mark={mark}>
                      {marks[mark]}
                    </span>
                  )}
                  {owner && owner.id !== category?.id && (
                    <small>继承自 {owner.name}</small>
                  )}
                </summary>
                <p>{p.definition}</p>
                <small>{attributeRules(p)}</small>
                <div className="atlas-line">
                  {change ? (
                    <button
                      className="text-link"
                      onClick={() =>
                        go("ontology", domain, "review", "", change.id)
                      }
                    >
                      {change.status === "approved" ? "待发布" : "待审核"} ·
                      查看变更 ↗
                    </button>
                  ) : (
                    <>
                      <button
                        className="text-link"
                        onClick={() =>
                          go("ontology", domain, "attributes", "", p.id)
                        }
                      >
                        查看属性 ↗
                      </button>
                      {origin && (
                        <button
                          className="text-link"
                          onClick={() =>
                            go("ontology", domain, "review", "", origin.id)
                          }
                        >
                          发布记录与证据 · v{origin.version} ↗
                        </button>
                      )}
                    </>
                  )}
                </div>
              </details>
            );
          })}
        </>
      )}
      {(isClass || !!predicates.length) && (
        <>
          <h4>
            对象属性 · {predicates.length}
            {canCreate && (
              <button
                className="text-link"
                aria-label="新增对象属性"
                onClick={() => create("predicates")}
              >
                ＋ 新增
              </button>
            )}
          </h4>
          {!predicates.length && <small>暂无直接关联的对象属性</small>}
          {!!outgoing.length && (
            <>
              <small className="atlas-direction">出向关系</small>
              {outgoing.map(relation)}
            </>
          )}
          {!!incoming.length && (
            <>
              <small className="atlas-direction">入向关系</small>
              {incoming.map(relation)}
            </>
          )}
        </>
      )}
      {isClass && (
        <>
          <h4>类层级 · {hierarchy.length}</h4>
          {hierarchy.length ? (
            hierarchy.map(relation)
          ) : (
            <small>暂无直接上下位类</small>
          )}
        </>
      )}
      {(isClass || node.kind === "concept" || !!mappings.length) && (
        <>
          <h4>概念映射{concepts && " · " + mappings.length}</h4>
          {!concepts ? (
            <button className="text-link" onClick={showConcepts}>
              显示概念映射
            </button>
          ) : mappings.length ? (
            mappings.map(relation)
          ) : (
            <small>暂无关联类的概念映射</small>
          )}
        </>
      )}
    </>
  );
}

export function AtlasDetails({
  domain,
  item: n,
  select,
  scene,
  model,
  res,
  info,
  task,
  board,
  chooseTask,
  embedded,
  proposed,
  concepts,
  showConcepts,
}: {
  domain: string;
  item: Item;
  select: (id: string) => void;
  scene: Scene;
  model: SourceModel;
  res: Resources;
  info: SetIndex;
  task: string;
  board: BoardResult;
  chooseTask: (task: string) => void;
  embedded: boolean;
  proposed: boolean;
  concepts: boolean;
  showConcepts: () => void;
}) {
  const [more, show] = useState(false);
  const id = n.resource || "";
  const isClass = n.kind === "class" || n.kind === "parent",
    concept = n.kind === "concept" || n.kind === "mapping";
  const byId = (key?: string) => scene.nodes.find((v) => v.id === key);
  const name = (key?: string) => byId(key)?.name || "";
  const key =
    n.kind === "mapping"
      ? n.sourceId
      : n.kind === "parent"
        ? classKey(id)
        : n.id;
  const inverse =
    n.kind === "predicate" &&
    scene.edges.find(
      (e) =>
        e.kind === "predicate" &&
        e.mark !== "remove" &&
        (e.resource === n.inverse_id || e.inverse_id === n.resource),
    );
  const origins = model.history.filter(
    (h) =>
      h.id === n.action ||
      (resourceKey(h.proposal) === key && h.status === "published"),
  );
  const associated = res.items.filter(
    (s) =>
      s.status === "transferred" &&
      s.destination &&
      ((isClass &&
        ["type", "type_edit"].includes(s.destination.kind) &&
        s.destination.id === id) ||
        (s.destination.kind === "change" &&
          origins.some((h) => h.id === s.destination!.id)) ||
        (concept &&
          s.destination.kind === "draft" &&
          s.destination.library === n.library &&
          s.destination.id === id)),
  );
  const hits = board.data ? sourceRows(n, board.data.items) : [];
  const feedback = origins.filter((o) => o.task && o.relation);
  const sourceIds = new Set(
    [n.action, ...origins.map((o) => o.id)].filter(Boolean) as string[],
  );
  const pending = info.items.filter((c) => resourceKey(c.proposal) === key);
  const title = n.kind === "mapping" ? name(n.sourceId) : n.name;
  const review = (k: string) => go("ontology", domain, "review", "", k);
  return (
    <div className="atlas-detail">
      <div className="atlas-line">
        <span className="atlas-tag" data-mark={n.mark}>
          {titles[n.kind]} · {n.inactive ? "待核" : marks[n.mark]}
        </span>
        {n.revision && <small>修订 {n.revision}</small>}
      </div>
      <h2>{title}</h2>
      {n.sourceId && n.targetId && (
        <div className="atlas-path">
          <button onClick={() => select(n.sourceId!)}>
            {name(n.sourceId)}
          </button>
          <span> → {n.name} → </span>
          <button onClick={() => select(n.targetId!)}>
            {name(n.targetId)}
          </button>
        </div>
      )}
      {n.old && <small>原配置　{n.old}</small>}
      {n.oldDefinition && n.oldDefinition !== n.description && (
        <small>原定义　{n.oldDefinition}</small>
      )}
      {n.oldExpressions && (
        <ExpressionDiff before={n.oldExpressions} after={n.expressions || []} />
      )}
      {n.library && (
        <p>
          {n.library} · {links[n.link || ""]} · {id}
        </p>
      )}
      {n.description && <p>{n.description}</p>}
      {n.kind === "predicate" && (
        <>
          <small>关系谓词 · {id}</small>
          {inverse && (
            <button className="text-link" onClick={() => select(inverse.id)}>
              逆属性 · {inverse.name} ↗
            </button>
          )}
        </>
      )}
      {!!n.expressions?.length && (
        <p className="atlas-terms">{n.expressions.join("、")}</p>
      )}
      {n.kind === "slot" && <small>点击相关连线可以查看谓词定义。</small>}
      <div className="atlas-line">
        {n.action && (
          <Button size="sm" variant="outline" onClick={() => review(n.action!)}>
            查看审核项 <ArrowUpRight />
          </Button>
        )}
        {n.kind === "predicate" && res.predicates[id]?.enabled && (
          <button
            className="text-link"
            onClick={() => go("ontology", domain, "predicates", "", id)}
          >
            查看生效对象属性 ↗
          </button>
        )}
        {isClass && (
          <button className="text-link" onClick={() => go("types", domain, id)}>
            维护语义类型 ↗
          </button>
        )}
        {concept && (
          <button
            className="text-link"
            onClick={() =>
              go("ontology", domain, "bindings", n.library || "", id)
            }
          >
            查看概念映射 ↗
          </button>
        )}
        {pending
          .filter((c) => c.id !== n.action)
          .map((c) => (
            <button
              className="text-link"
              key={c.id}
              onClick={() => review(c.id)}
            >
              查看待处理变更 ↗
            </button>
          ))}
      </div>
      {!n.sourceId && (
        <NodeDetails
          domain={domain}
          node={n}
          scene={scene}
          model={model}
          select={select}
          embedded={embedded}
          proposed={proposed}
          concepts={concepts}
          showConcepts={showConcepts}
        />
      )}
      {n.kind !== "slot" && (
        <>
          <h4>
            <FileText size={14} /> 建模依据
          </h4>
          {associated.map((s) => (
            <SuggestionSources key={s.id} s={s} domain={domain} />
          ))}
          {feedback.map((h) => (
            <button
              key={h.id}
              className="atlas-source"
              onClick={() => go("graph-review", domain, h.task!, h.relation!)}
            >
              {h.proposal.subject} → {h.proposal.raw} → {h.proposal.object}
              <small>
                原文反馈 · {h.task} · {h.proposal.unit} ↗
              </small>
            </button>
          ))}
          {!associated.length && !feedback.length && (
            <small>尚未关联原文反馈或建模建议。</small>
          )}
          {origins
            .filter((h) => h.status === "published")
            .map((h) => (
              <button
                key={h.id}
                className="text-link"
                onClick={() => review(h.id)}
              >
                查看发布记录 · 版本 {h.version} ↗
              </button>
            ))}
          {isClass && id && <ClassProof domain={domain} id={id} />}
          {!embedded && (
            <ChangeLinks
              domain={domain}
              info={info}
              ids={[...sourceIds, ...pending.map((p) => p.id)]}
              rows={
                n.kind === "predicate"
                  ? hits.filter((r) => r.source === "graph")
                  : []
              }
              task={task}
              focus={n.action || n.id}
            />
          )}
          {task && (
            <>
              <h4>
                文档线索{" "}
                <select
                  aria-label="线索来源任务"
                  value={task}
                  onChange={(e) => {
                    show(false);
                    chooseTask(e.target.value);
                  }}
                >
                  {info.tasks.map((t) => (
                    <option key={t.id}>{t.id}</option>
                  ))}
                </select>
              </h4>
              <small>
                按
                {isClass
                  ? "抽取时的类型编号"
                  : concept
                    ? "词库与概念编号"
                    : "已映射谓词或原文表达"}
                匹配，线索不计为建模依据。
              </small>
              {!board.data ? (
                <Feedback error={board.error} />
              ) : (
                <>
                  {!hits.length && <p>所选任务没有匹配线索。</p>}
                  {hits.slice(0, more ? hits.length : 3).map((r) => (
                    <FactSource key={r.id} r={r} domain={domain} />
                  ))}
                  {hits.length > 3 && (
                    <button className="text-link" onClick={() => show(!more)}>
                      {more ? "收起" : "展开全部 " + hits.length + " 条"}
                    </button>
                  )}
                  {hits.length > 0 && (
                    <button
                      className="text-link"
                      onClick={() =>
                        go("graph-groups", domain, task, hits[0].id)
                      }
                    >
                      从原文进入关系聚合 ↗
                    </button>
                  )}
                </>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

export function Progress({
  domain,
  model,
  res,
  info,
  task,
  board,
  overlay,
}: {
  domain: string;
  model: SourceModel;
  res: Resources;
  info: SetIndex;
  task: string;
  board: BoardResult;
  overlay: () => void;
}) {
  const types = model.classes,
    parents = types.filter((t) => t.ancestors.length).length;
  const waiting = Object.values(res.existing).filter(
    (t) => t.kind === "class",
  ).length;
  const pending = res.items.filter((s) =>
    ["draft", "submitted"].includes(s.status),
  );
  const open = info.sets.filter((s) => s.status === "draft");
  const queue = [...info.items, ...model.attributeChanges];
  const approved = queue.filter((i) => i.status === "approved").length;
  const exact = info.items.filter((i) => i.proposal.link === "class").length;
  const unresolved = Object.values(res.predicates).filter(
    (p) => p.enabled && (!p.subject_type || !p.object_type),
  );
  const step = (name: string, detail: string, click: () => void) => (
    <button className="atlas-step" onClick={click}>
      <span>
        <b>{name}</b>
        <small>{detail}</small>
      </span>
      <ChevronRight size={15} />
    </button>
  );
  return (
    <div className="atlas-detail">
      <h4>
        <GitBranch size={16} /> 类与类型依据
      </h4>
      {step(
        types.length + " 个生效类 · " + parents + " 个有上位类",
        !types.length
          ? "提出首个语义类型"
          : !parents
            ? "当前没有层级连线。可在语义类型中设置上位类型。"
            : "检查分类定义与上下位路径",
        () => go("types", domain),
      )}
      {waiting > 0 &&
        step(
          waiting + " 个类型待处理",
          "在语义类型中核对，审核通过后生效",
          () =>
            go(
              "types",
              domain,
              Object.values(res.existing).find((t) => t.kind === "class")!.id,
            ),
        )}
      {!Object.values(res.predicates).some((p) => p.enabled) &&
        step("尚无生效谓词", "先从原文确认方向和用法，或维护已有定义。", () =>
          go("ontology", domain, "predicates"),
        )}
      {!res.bindings.some((b) => b.link !== "none") &&
        step(
          "暂无生效概念映射",
          info.items.some((c) => c.kind === "binding")
            ? "先试算待审映射对原图的影响。"
            : "查看词库概念是否需要补充类型依据。",
          () =>
            go(
              "ontology",
              domain,
              info.items.some((c) => c.kind === "binding")
                ? "sets"
                : "bindings",
            ),
        )}
      {unresolved.length > 0 &&
        step(
          unresolved.length + " 个启用谓词未限制一端或两端类型",
          "按需核对适用范围，允许不限制类型。",
          () => go("ontology", domain, "predicates", "", unresolved[0].id),
        )}
      <h4>
        <Network size={15} /> 证据与审核
      </h4>
      {!task &&
        step("没有可回放的图谱任务", "完成任务后可选取原文证据。", () =>
          go("graph"),
        )}
      {board.error && <p className="error">{board.error}</p>}
      {task &&
        board.data &&
        step(
          task +
            " · " +
            (board.data.stats.classifications.unreviewed || 0) +
            " 条证据待审核",
          board.data.stats.distinct +
            " 条去重证据 · " +
            board.data.stats.positions +
            " 个原文位置",
          () => go("graph-review", domain, task),
        )}
      {step(
        pending.length + " 条建议待处理",
        res.items.filter((s) => s.status === "transferred").length +
          " 条已转交 · 查看建模依据",
        () => go("ontology", domain, "suggestions", "", pending[0]?.id || ""),
      )}
      {step(
        queue.length - approved + " 项待审核 · " + approved + " 项待发布",
        exact
          ? exact + " 项声明概念与类含义一致，请核对映射方式。"
          : "查看本体审核队列",
        () => go("ontology", domain, "review"),
      )}
      {step(
        open.length + " 个未归档方案",
        task ? "检查依赖，预览原图映射影响" : "先完成图谱任务，再试算影响",
        () => go("ontology", domain, "sets"),
      )}
      {queue.length > 0 && (
        <Button size="sm" variant="outline" onClick={overlay}>
          在图上看拟议变更
        </Button>
      )}
    </div>
  );
}
