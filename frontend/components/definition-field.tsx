"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { LoaderCircle, Sparkles } from "lucide-react";
import { Button } from "./ui/button";
import { Feedback } from "./shared";
import {
  corpusLink,
  message,
  post,
  type DefinitionOrigin,
  type DefinitionSuggestion,
} from "@/lib/api";

export type DefinitionDraft = {
  text: string;
  isCandidateDefault?: boolean;
  suggestion?: DefinitionSuggestion;
};

export function matchingSuggestion(
  draft: DefinitionDraft,
  name: string,
  type: string,
) {
  const suggestion = draft.suggestion;
  return suggestion?.name === name.trim() &&
    (!suggestion.semantic_type || suggestion.semantic_type === type.trim())
    ? suggestion
    : undefined;
}

export function DefinitionBasis({
  origin,
  edited,
  expanded = false,
}: {
  origin: DefinitionOrigin;
  edited?: boolean;
  expanded?: boolean;
}) {
  const { basis } = origin;
  return (
    <details className="definition-basis" open={expanded}>
      <summary>定义依据 · Qwen4 草拟{edited && "，经编辑"}</summary>
      <blockquote>{basis.quote}</blockquote>
      <small>
        {basis.url ? (
          <a href={basis.url} download>
            {basis.source} {basis.source_version}
          </a>
        ) : (
          basis.source
        )}
        {basis.unit && " · " + basis.unit}
        {basis.location && " · " + basis.location}
        {" · 字符 [" + basis.start + ", " + basis.end + ")"}
        {basis.domain && basis.corpus_version && (
          <a
            href={corpusLink(basis.domain, basis.corpus_version, basis.unit)}
            target="_blank"
            rel="noreferrer"
          >
            　查看语料
          </a>
        )}
      </small>
      <small>{origin.model}</small>
    </details>
  );
}

export function DefinitionField({
  lib,
  name,
  semanticType,
  candidate,
  draft,
  change,
}: {
  lib: string;
  name: string;
  semanticType: string;
  candidate?: string;
  draft: DefinitionDraft;
  change: (next: DefinitionDraft) => void;
}) {
  const currentDraft = useRef(draft);
  const sourceBox = useRef<HTMLDetailsElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [context, setContext] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [alternative, setAlternative] = useState<DefinitionSuggestion>();
  const accepted = matchingSuggestion(draft, name, semanticType);
  useLayoutEffect(() => {
    currentDraft.current = draft;
  }, [draft]);
  useEffect(() => {
    setAlternative(undefined);
    setError("");
    setBusy(false);
    return () => pending.current?.abort();
  }, [lib, candidate, name, semanticType, context]);

  function apply(suggestion: DefinitionSuggestion) {
    change({ text: suggestion.definition, suggestion });
    setAlternative(undefined);
  }
  async function generate() {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    setAlternative(undefined);
    try {
      const suggestion = await post<DefinitionSuggestion>(
        "/libraries/" + lib + "/definition-suggestions",
        {
          name: name.trim(),
          semantic_type: semanticType.trim(),
          candidate,
          context,
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      const latest = currentDraft.current;
      if (latest.isCandidateDefault || !latest.text.trim()) apply(suggestion);
      else setAlternative(suggestion);
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(message(e));
        if (sourceBox.current) sourceBox.current.open = true;
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <div className="definition-field">
      <label>
        定义
        <textarea
          aria-label="定义"
          required
          maxLength={3000}
          value={draft.text}
          onChange={(e) =>
            change({
              text: e.target.value,
              suggestion: e.target.value.trim() ? accepted : undefined,
            })
          }
        />
      </label>
      <Button
        type="button"
        size="sm"
        variant="outline"
        onClick={generate}
        disabled={busy || !name.trim()}
        title={name.trim() ? undefined : "先填写规范名"}
      >
        {busy ? <LoaderCircle className="animate-spin" /> : <Sparkles />}
        {busy ? "Qwen4 正在生成…" : "根据上下文生成"}
      </Button>
      <details className="definition-context" ref={sourceBox}>
        <summary>{candidate ? "补充参考原文" : "提供参考原文"}</summary>
        <label>
          参考原文
          <textarea
            aria-label="参考原文"
            value={context}
            maxLength={6000}
            onChange={(e) => setContext(e.target.value)}
            placeholder={
              candidate
                ? "可粘贴解释这个写法的原文"
                : "留空时，从领域语料库的最新版本查找含规范名的原文"
            }
          />
        </label>
      </details>
      {error && <Feedback error={error} />}
      {alternative ? (
        <div className="definition-alternative" role="status">
          <h4>建议定义</h4>
          <p>{alternative.definition}</p>
          <DefinitionBasis origin={alternative} expanded />
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => apply(alternative)}
          >
            采用此定义
          </Button>
        </div>
      ) : (
        accepted && (
          <DefinitionBasis
            origin={accepted}
            expanded
            edited={draft.text !== accepted.definition}
          />
        )
      )}
    </div>
  );
}
