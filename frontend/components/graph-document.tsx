"use client";

import { useEffect, useRef, useState } from "react";
import {
  Crosshair,
  Download,
  FileText,
  Minus,
  Plus,
  Search,
} from "lucide-react";
import { SuperDoc, type BlocksListResult } from "superdoc";
import "superdoc/style.css";
import type { Highlight, Source } from "@/lib/graph";
import { Feedback } from "./shared";

type Props = {
  url: string;
  name: string;
  source?: Source;
  marks: Highlight[];
  locate: number;
  search: (text: string) => void;
};

type Block = BlocksListResult["blocks"][number];
type Reader = NonNullable<NonNullable<SuperDoc["activeEditor"]>["doc"]>;

async function indexDocument(doc: Reader) {
  const blocks: Block[] = [];
  for (;;) {
    const page = await doc.blocks.list({
      includeText: true,
      offset: blocks.length,
      limit: 200,
    });
    blocks.push(...page.blocks);
    if (!page.blocks.length || blocks.length >= page.total) break;
  }
  const tables = blocks.filter((b) => b.nodeType === "table");
  const cells = new Map<number, Map<string, string>>();
  return async (source: Source) => {
    const address = /^T(\d+)R(\d+)C(\d+)$/.exec(source.unit);
    if (address) {
      const n = Number(address[1]);
      const table = tables[n - 1];
      if (!table) return;
      if (!cells.has(n)) {
        const result = await doc.tables.getCells({ nodeId: table.nodeId });
        const map = new Map<string, string>();
        for (const cell of result.cells) {
          if (cell.firstParagraphNodeId)
            map.set(
              "T" +
                n +
                "R" +
                (cell.rowIndex + 1) +
                "C" +
                (cell.columnIndex + 1),
              cell.firstParagraphNodeId,
            );
        }
        cells.set(n, map);
      }
      const blockId = cells.get(n)?.get(source.unit);
      if (blockId)
        return {
          blockId,
          offset: 0,
          length: source.text.split("\n")[0].length,
        };
      return;
    }
    const value = source.text.trim();
    const same = (b?: Block) =>
      b?.nodeType !== "table" && b?.text?.trim() === value;
    if (source.unit.startsWith("H")) {
      const parts = await doc.headerFooters.parts.list({ kind: "header" });
      const name = source.location.match(/header\d+\.xml/)?.[0];
      const part = parts.items.find(
        (p) => name && p.partPath.endsWith("/" + name),
      );
      if (!part) return;
      const story = {
        kind: "story",
        storyType: "headerFooterPart",
        refId: part.refId,
      } as const;
      const page = await doc.blocks.list({ in: story, includeText: true });
      const matches = page.blocks.filter(same);
      if (matches.length !== 1) return;
      const b = matches[0];
      return {
        story,
        blockId: b.nodeId,
        offset: b.text!.indexOf(value) - source.text.indexOf(value),
        length: b.text!.length,
      };
    }
    if (!source.unit.startsWith("P")) return;
    const byPosition = blocks[Number(source.unit.slice(1))];
    // Some Word elements don't contribute a rendered block. Fall back to a
    // unique paragraph match, never the first occurrence of a repeated word.
    const matches = same(byPosition) ? [byPosition] : blocks.filter(same);
    if (matches.length !== 1) return;
    const block = matches[0];
    return {
      blockId: block.nodeId,
      offset: block.text!.indexOf(value) - source.text.indexOf(value),
      length: block.text!.length,
    };
  };
}

async function makeReader(sd: SuperDoc) {
  const doc = sd.activeEditor?.doc;
  if (!doc) throw new Error("文档不可用");
  const resolve = await indexDocument(doc);
  const layer = sd.ui.decorations.highlight("extraction-evidence", {
    className: "evidence-cell",
  });
  return { sd, resolve, layer };
}

export default function GraphDocument({
  url,
  name,
  source,
  marks,
  locate,
  search,
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [reader, setReader] =
    useState<Awaited<ReturnType<typeof makeReader>>>();
  const [zoom, setZoom] = useState(100);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [selected, setSelected] = useState("");
  const [retry, setRetry] = useState(0);
  const [jump, setJump] = useState(0);
  const [visibility, setVisibility] = useState<"initial" | "hidden" | "shown">(
    "initial",
  );
  const opened = visibility !== "initial";

  // Defer opening offscreen mobile documents. Keep the instance alive when the
  // graph is maximized, then re-locate the selection once the pane has a size.
  useEffect(() => {
    const observer = new ResizeObserver(([{ contentRect }]) => {
      if (contentRect.width && contentRect.height) setVisibility("shown");
      else setVisibility((v) => (v === "initial" ? v : "hidden"));
    });
    observer.observe(host.current!);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    const { signal } = controller;
    const container = host.current!;
    let instance: SuperDoc | undefined;
    let unsubscribe: (() => void) | undefined;
    setReader(undefined);
    setError("");
    setStatus("");
    setSelected("");
    function fail() {
      if (!signal.aborted) setError("无法载入原件，请重试或下载查看。");
    }
    async function open() {
      const response = await fetch(url, { signal });
      if (!response.ok) throw new Error("原件下载失败");
      const bytes = await response.arrayBuffer();
      if (signal.aborted) return;
      const file = new File([bytes], name, {
        type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      });
      instance = new SuperDoc({
        selector: container,
        document: file,
        documentMode: "viewing",
        role: "viewer",
        ui: false,
        hyperlinks: false,
        allowSelectionInViewMode: true,
        interaction: {
          comments: { level: "read" },
          trackedChanges: { allowDecisions: false },
        },
        telemetry: { enabled: false },
        zoom: { mode: "fit-width" },
        onZoomChange: ({ zoom }) => {
          if (!signal.aborted) setZoom(Math.round(zoom));
        },
        onContentError: fail,
        onException: fail,
        onReady: ({ superdoc }) => {
          if (signal.aborted) return;
          setZoom(Math.round(superdoc.getZoom()));
          setError("");
          const selection = superdoc.ui.selection;
          unsubscribe = selection.subscribe(() => {
            const s = selection.getSnapshot();
            if (!signal.aborted)
              setSelected(s.empty ? "" : s.quotedText.trim().slice(0, 120));
          });
          makeReader(superdoc)
            .then((value) => {
              if (!signal.aborted) setReader(value);
            })
            .catch(() => {
              if (!signal.aborted)
                setStatus("自动定位不可用，请对照证据查看原文");
            });
        },
      });
    }
    void open().catch(fail);
    return () => {
      controller.abort();
      unsubscribe?.();
      instance?.destroy();
      container.replaceChildren();
    };
  }, [url, name, retry, opened]);

  useEffect(() => {
    if (!reader || visibility !== "shown") return;
    let cancelled = false;
    reader.layer.clear();
    setStatus("");
    if (!source) return;
    const target = source;
    async function focus({ resolve, layer, sd }: NonNullable<typeof reader>) {
      const pos = await resolve(target);
      if (cancelled) return;
      if (!pos) throw new Error("没有唯一对应位置");
      const address = {
        kind: "text" as const,
        blockId: pos.blockId,
        ...("story" in pos ? { story: pos.story } : {}),
      };
      const ranges = marks
        .map((m) => ({
          className: "evidence-" + m.role,
          target: {
            ...address,
            range: { start: m.start + pos.offset, end: m.end + pos.offset },
          },
        }))
        .filter(
          ({ target: t }) => t.range.start >= 0 && t.range.end <= pos.length,
        );
      const at = ranges[0]?.target ?? {
        ...address,
        range: { start: 0, end: Math.min(1, pos.length) },
      };
      // Repeated headers share one story. A decoration can reappear on a later
      // page after switching evidence, so highlight the excerpt only for headers.
      if (!target.unit.startsWith("H")) layer.replace(ranges);
      const result = await sd.ui.viewport.scrollIntoView({
        target: at,
        block: "center",
        behavior: "instant",
      });
      if (!result.success && !cancelled) throw new Error("无法滚动到证据");
      if (cancelled) return;
      if (target.unit.startsWith("H"))
        setStatus(target.unit + "　已定位页眉，文字高亮见证据摘录");
      else if (ranges.length < marks.length)
        setStatus(target.unit + "　已定位原文，请对照证据查看完整内容");
    }
    void focus(reader).catch(() => {
      if (!cancelled)
        setStatus(
          target.unit +
            "　" +
            (target.unit.startsWith("H")
              ? "页眉内容见证据摘录"
              : "未能精确定位，请对照证据查看原文"),
        );
    });
    return () => {
      cancelled = true;
    };
  }, [reader, source, marks, locate, jump, visibility, zoom]);

  const viewer = reader?.sd;
  return (
    <div className="graph-file">
      <div className="graph-filebar">
        <FileText size={17} />
        <a title={name + " · 下载原件"} href={url} download>
          {name}
          <Download size={13} />
        </a>
        <div className="graph-tools">
          <button
            title="缩小原文"
            aria-label="缩小原文"
            disabled={!viewer || zoom <= 25}
            onClick={() => viewer?.setZoom(Math.max(25, zoom - 10))}
          >
            <Minus />
          </button>
          <button
            title="适应页宽"
            aria-label="适应页宽"
            disabled={!viewer}
            onClick={() => viewer?.setZoomMode("fit-width")}
          >
            {viewer ? zoom + "%" : "—"}
          </button>
          <button
            title="放大原文"
            aria-label="放大原文"
            disabled={!viewer || zoom >= 250}
            onClick={() => viewer?.setZoom(Math.min(250, zoom + 10))}
          >
            <Plus />
          </button>
          <button
            title="定位当前证据"
            aria-label="定位当前证据"
            disabled={!viewer || !source}
            onClick={() => setJump((x) => x + 1)}
          >
            <Crosshair />
          </button>
        </div>
      </div>
      <div className="graph-paper">
        <div className="graph-superdoc" ref={host} />
        {((!reader && !status) || error) && (
          <div className="graph-load">
            <Feedback error={error} text="正在载入原文…" />
            {error && (
              <button
                className="text-link"
                onClick={() => setRetry((n) => n + 1)}
              >
                重新加载
              </button>
            )}
          </div>
        )}
        {!!selected && (
          <button
            className="graph-selection"
            onClick={() => {
              search(selected);
              setSelected("");
            }}
          >
            <Search size={14} />
            查找所选文字
          </button>
        )}
      </div>
      <div className="graph-filefoot">
        <span>
          {status ||
            (source ? source.unit + "　" + source.location : "原文预览")}
        </span>
        <span>SuperDoc · 只读</span>
      </div>
    </div>
  );
}
