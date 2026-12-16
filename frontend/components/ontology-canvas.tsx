"use client";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D, {
  type ForceGraphMethods,
  type LinkObject,
} from "react-force-graph-2d";
import { Plus, Minus, Maximize, Crosshair, RotateCcw } from "lucide-react";
import { place, type Arc, type Point } from "@/lib/ontology-layout";
import type { Item, Scene } from "@/lib/ontology-map";

const font = '"Microsoft YaHei", "PingFang SC", sans-serif';
const safe = (s: string) =>
  s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const color = (n: Item) =>
  n.mark === "remove" || n.inactive
    ? "#c64d55"
    : n.mark !== "live"
      ? "#c07020"
      : n.kind === "mapping" || n.kind === "concept"
        ? "#00867b"
        : n.kind === "parent"
          ? "#7753c0"
          : "#385aca";
type Context = CanvasRenderingContext2D;
function box(
  ctx: Context,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  ctx.beginPath();
  ctx.roundRect(x - w / 2, y - h / 2, w, h, r);
}
function clip(ctx: Context, label: string, max: number) {
  if (ctx.measureText(label).width <= max) return label;
  const chars = Array.from(label);
  while (chars.length && ctx.measureText(chars.join("") + "…").width > max)
    chars.pop();
  return chars.join("") + "…";
}
function node(
  n: Point,
  ctx: Context,
  hot: boolean,
  near: boolean,
  k: number,
  hit?: string,
) {
  const { x, y, w, h } = n;
  const c = color(n),
    slot = n.kind === "slot",
    term = n.kind === "concept";
  ctx.save();
  box(ctx, x, y, w, h, term ? 15 : 9);
  if (hit) {
    ctx.fillStyle = hit;
    ctx.fill();
    ctx.restore();
    return;
  }
  if (!slot) {
    ctx.shadowColor = hot ? "#3152bd26" : "#15285b0b";
    ctx.shadowOffsetY = 2;
    ctx.shadowBlur = hot ? 8 : 4;
  }
  ctx.fillStyle = hot
    ? c
    : slot
      ? "#f2f4f8"
      : n.mark === "remove"
        ? "#fff2f4"
        : n.mark !== "live"
          ? "#fff8ed"
          : term
            ? "#eafaf7"
            : near
              ? "#ebf2ff"
              : "#fff";
  ctx.fill();
  ctx.shadowColor = "transparent";
  ctx.lineWidth = (near ? 1.7 : 1) / Math.max(0.72, k);
  ctx.strokeStyle = hot || near || term || n.mark !== "live" ? c : "#c6d2e5";
  if (n.mark !== "live" || slot) ctx.setLineDash([5, 3]);
  ctx.stroke();
  ctx.setLineDash([]);
  const icon = !term && !slot;
  if (icon) {
    const left = x - w / 2 + 18;
    ctx.fillStyle = hot ? "white" : near || n.mark !== "live" ? c : "#6d86c8";
    ctx.beginPath();
    for (let j = 0; j < 6; j++) {
      const angle = (j * Math.PI) / 3;
      ctx.lineTo(left + 6 * Math.sin(angle), y + 6 * Math.cos(angle));
    }
    ctx.closePath();
    ctx.fill();
  }
  ctx.font =
    (hot || near ? "600 " : "500 ") +
    Math.max(term ? 13 : 14, Math.min(term ? 16 : 17, 11 / k)) +
    "px " +
    font;
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  ctx.fillStyle = hot
    ? "white"
    : slot
      ? "#5b687e"
      : n.mark === "remove"
        ? "#994150"
        : term && n.mark === "live"
          ? "#06675e"
          : "#182e54";
  ctx.fillText(
    clip(ctx, n.name, w - (icon ? 38 : 14)),
    x + (icon ? 9 : 0),
    y + 1,
  );
  ctx.restore();
}
function edge(
  e: LinkObject<Point, Arc>,
  ctx: Context,
  k: number,
  active: boolean,
  hit?: string,
) {
  const a = e.source as Point,
    b = e.target as Point;
  if (!a || !b || typeof a !== "object" || typeof b !== "object") return;
  const c = color(e),
    dx = b.x - a.x,
    dy = b.y - a.y,
    loop = a === b;
  const same = Math.abs(dx) < 5;
  const sign = dx < 0 ? -1 : 1;
  const midX =
    (a.x + b.x) / 2 +
    (same && !loop && !e.vertical ? (a.x < 0 ? -117 : 117) : 0);
  const midY = (a.y + b.y) / 2 + (loop ? -e.bend : e.bend * sign);
  const cx = 2 * midX - (a.x + b.x) / 2,
    cy = 2 * midY - (a.y + b.y) / 2;
  // Intersect the actual curve with the node border so the tip follows its tangent.
  let endX = b.x + 30,
    endY = b.y - b.h / 2,
    theta = Math.PI / 2;
  if (!loop && !hit) {
    let low = 0,
      high = 1;
    for (let i = 0; i < 12; i++) {
      const t = (low + high) / 2,
        u = 1 - t;
      endX = u * u * a.x + 2 * u * t * cx + t * t * b.x;
      endY = u * u * a.y + 2 * u * t * cy + t * t * b.y;
      if (
        Math.abs(endX - b.x) < b.w / 2 + 1 &&
        Math.abs(endY - b.y) < b.h / 2 + 1
      )
        high = t;
      else low = t;
    }
    theta = Math.atan2(
      (1 - low) * (cy - a.y) + low * (b.y - cy),
      (1 - low) * (cx - a.x) + low * (b.x - cx),
    );
  }
  ctx.save();
  ctx.beginPath();
  if (loop) {
    ctx.moveTo(a.x - 30, a.y);
    ctx.bezierCurveTo(a.x - 85, midY - 27, a.x + 85, midY - 27, endX, endY);
  } else {
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(cx, cy, b.x, b.y);
  }
  if (!hit && e.mark !== "live") ctx.setLineDash([6, 4]);
  ctx.strokeStyle = hit || c;
  ctx.lineWidth = (hit ? 12 : active ? 2.6 : 1.55) / Math.max(0.68, k);
  ctx.stroke();
  ctx.setLineDash([]);
  if (!hit) {
    ctx.beginPath();
    ctx.moveTo(endX, endY);
    ctx.lineTo(
      endX - 10 * Math.cos(theta - 0.43),
      endY - 10 * Math.sin(theta - 0.43),
    );
    ctx.lineTo(
      endX - 10 * Math.cos(theta + 0.43),
      endY - 10 * Math.sin(theta + 0.43),
    );
    ctx.closePath();
    ctx.fillStyle = c;
    ctx.fill();
  }
  if (e.kind !== "mapping" || active) {
    ctx.font =
      "600 " +
      (e.kind === "mapping" ? 11 : Math.max(13, Math.min(16, 11 / k))) +
      "px " +
      font;
    const max =
      e.kind === "mapping"
        ? 92
        : e.vertical
          ? 132
          : Math.max(88, Math.min(172, Math.abs(dx) - a.w - 28));
    const label = clip(
      ctx,
      (e.mark === "remove"
        ? "− "
        : e.mark === "add"
          ? "+ "
          : e.mark === "edit"
            ? "改 · "
            : "") + e.name,
      max,
    );
    const w = ctx.measureText(label).width + 16;
    box(ctx, midX, midY, w, 24, 6);
    ctx.fillStyle = hit || (active ? c : "#ffffff");
    ctx.fill();
    if (!hit) {
      ctx.strokeStyle = c;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = active ? "white" : c;
      ctx.fillText(label, midX, midY + 1);
    }
  }
  ctx.restore();
}
export default function OntologyCanvas({
  scene,
  current,
  select,
}: {
  scene: Scene;
  current?: Item;
  select: (id: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null),
    graph = useRef<ForceGraphMethods<Point, Arc> | undefined>(undefined);
  const [[w, h], resize] = useState([0, 0]),
    [revision, reset] = useState(0);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([e]) => {
      const { width, height } = e.contentRect;
      if (width && height) resize([Math.floor(width), Math.floor(height)]);
    });
    observer.observe(host.current!);
    return () => observer.disconnect();
  }, []);
  const { data, scale } = useMemo(
    () => place(scene, w, h),
    [scene, w, h, revision],
  );
  const nearby = new Set([current?.sourceId, current?.targetId]);
  for (const e of scene.edges)
    if (current && (current.id === e.sourceId || current.id === e.targetId)) {
      nearby.add(e.sourceId);
      nearby.add(e.targetId);
    }
  const fit = () => {
    graph.current?.centerAt(0, 0);
    graph.current?.zoom(scale);
  };
  const fitted = useRef<typeof data | null>(null);
  function zoomBy(ratio: number) {
    const g = graph.current;
    if (g) g.zoom(Math.max(0.1, Math.min(6, g.zoom() * ratio)), 160);
  }
  function focus() {
    const g = graph.current;
    const targets = data.nodes.filter(
      (n) =>
        n.id === current?.id ||
        n.id === current?.sourceId ||
        n.id === current?.targetId,
    );
    if (!g || !targets.length) return;
    const a = targets[0],
      b = targets[1] || a;
    g.centerAt((a.x + b.x) / 2, (a.y + b.y) / 2, 200);
    g.zoom(
      Math.min(
        1.65,
        w / (Math.abs(a.x - b.x) + 216),
        h / (Math.abs(a.y - b.y) + 120),
      ),
      200,
    );
  }
  return (
    <div className="atlas-canvas" ref={host}>
      <div
        role="img"
        aria-label={
          "本体结构图，" +
          scene.nodes.length +
          " 个节点，" +
          scene.edges.length +
          " 条连线。也可用上方列表选择资源。"
        }
      >
        {!!w && !!h && !!data.nodes.length && (
          <ForceGraph2D<Point, Arc>
            ref={graph}
            width={w}
            height={h}
            graphData={data}
            minZoom={0.1}
            maxZoom={6}
            cooldownTicks={3}
            onEngineTick={() => {
              if (fitted.current !== data) {
                fitted.current = data;
                fit();
              }
            }}
            nodeLabel={(n) => safe(n.name)}
            linkLabel={(e) => safe(e.name)}
            nodeCanvasObject={(n, c, k) =>
              node(n, c, n.id === current?.id, nearby.has(n.id), k)
            }
            nodePointerAreaPaint={(n, hit, c, k) =>
              node(n, c, false, false, k, hit)
            }
            linkCanvasObject={(e, c, k) => edge(e, c, k, e.id === current?.id)}
            linkPointerAreaPaint={(e, hit, c, k) =>
              edge(e, c, k, e.id === current?.id, hit)
            }
            onNodeClick={(n) => select(n.id)}
            onLinkClick={(e) => select(e.id)}
            onNodeDragEnd={(n) => {
              n.fx = n.x;
              n.fy = n.y;
            }}
          />
        )}
      </div>
      {data.nodes.length > 0 && (
        <div className="atlas-tools">
          <button
            aria-label="放大图谱"
            title="放大"
            onClick={() => zoomBy(1.35)}
          >
            <Plus />
          </button>
          <button
            aria-label="缩小图谱"
            title="缩小"
            onClick={() => zoomBy(0.74)}
          >
            <Minus />
          </button>
          <button
            aria-label="聚焦所选资源"
            title="聚焦所选资源"
            onClick={focus}
          >
            <Crosshair />
          </button>
          <button aria-label="适应画布" title="适应画布" onClick={fit}>
            <Maximize />
          </button>
          <button
            aria-label="重置布局"
            title="重置布局"
            onClick={() => reset((n) => n + 1)}
          >
            <RotateCcw />
          </button>
        </div>
      )}
    </div>
  );
}
