import { stamp, type AiReview } from "@/lib/api";

export function AiReviewResult({
  term,
  result,
}: {
  term: string;
  result: AiReview;
}) {
  const target = result.comparisons.find((c) => c.id === result.concept);
  const outcome =
    result.action === "new"
      ? "新增概念草稿"
      : result.action === "alias"
        ? "归入「" + (target?.name || result.concept) + "」"
        : "保留待核";
  return (
    <details className="ai-review-result">
      <summary>
        {term} · {outcome}
      </summary>
      <p>原文指称{result.occurrence === "clear" ? "清楚" : "不确定"}</p>
      {result.type_context && (
        <p>
          候选类型 · {result.type_context.selected?.name || "未确定"}
          <small>
            {result.type_context.sources
              .filter((s) => s.label)
              .map((s) => s.task + " · " + s.label)
              .join(" / ")}
          </small>
        </p>
      )}
      {result.type_conflict && <p className="error">{result.type_conflict}</p>}
      {result.comparisons.length ? (
        <ul aria-label="逐概念同义判断">
          {result.comparisons.map((c) => (
            <li key={c.id}>
              <span>
                {c.name}
                <small>
                  {c.type && c.type + " · "}
                  {c.id}
                  {c.draft && " · 草稿"}
                  {c.exact && " · 写法精确命中"}
                </small>
              </span>
              <strong>
                {{ yes: "同义", no: "不同义", uncertain: "不确定" }[c.decision]}
              </strong>
            </li>
          ))}
        </ul>
      ) : (
        <p>审校时词库与草稿均为空。</p>
      )}
      {result.concept && <small>收录概念 {result.concept}</small>}
      <small>
        {result.version} · {result.model} · {stamp(result.created)}
      </small>
    </details>
  );
}
