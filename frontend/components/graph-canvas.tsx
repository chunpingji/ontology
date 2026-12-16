"use client";

import { useLayoutEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D, {
  type ForceGraphMethods,
  type NodeObject,
  type LinkObject,
} from "react-force-graph-2d";
import { Crosshair, Maximize, Minus, Plus, RotateCcw } from "lucide-react";
import type { Graph, Relation } from "@/lib/api";

type Entity = Graph["nodes"][number];
type Dot = Entity & {
  degree: number;
  color: string;
  ax: number;
  ay: number;
  above: boolean;
  overview: boolean;
};
type Node = NodeObject<Dot>;
type Edge = LinkObject<Dot, Relation>;
type Props = {
  rows: Relation[];
  allRows: Relation[];
  nodes: Map<string, Entity>;
  current: Relation;
  pick: (id: string) => void;
};

const colors = [
  "#4666d4",
  "#119486",
  "#9160c9",
  "#ce7730",
  "#c14c80",
  "#2082ac",
  "#6b8a39",
];
const font = '"Microsoft YaHei", "PingFang SC", sans-serif';
const radius = (n: Dot) => (n.degree > 1 ? 15 : 10);
const nodeFontSize = (scale: number) =>
  scale < 0.8 ? Math.min(31, Math.max(16, 10.5 / scale)) : 13;
const labelOffset = (n: Dot, scale: number) =>
  (n.above ? -1 : 1) * (radius(n) + nodeFontSize(scale) * 0.8 + 2);
const short = (s: string, size = 10) =>
  Array.from(s).length > size ? Array.from(s).slice(0, size).join("") + "…" : s;
function escape(s: string) {
  return s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function palette(nodes: Props["nodes"], rows: Relation[]) {
  const result = new Map<string, string>();
  for (const r of rows)
    for (const id of [r.subject, r.object]) {
      const n = nodes.get(id);
      if (n && !result.has(n.type))
        result.set(n.type, colors[result.size % colors.length]);
    }
  return result;
}

// Seed each connected component separately so unrelated facts don't overlap.
// ForceGraph mutates the simulation nodes and endpoints; keep the API data immutable.
function layout(
  rows: Relation[],
  nodes: Props["nodes"],
  color: Map<string, string>,
  width: number,
  height: number,
) {
  const neighbors = new Map<string, Set<string>>();
  const join = (a: string, b: string) => {
    if (!neighbors.has(a)) neighbors.set(a, new Set());
    neighbors.get(a)!.add(b);
  };
  for (const r of rows) {
    join(r.subject, r.object);
    join(r.object, r.subject);
  }
  const seen = new Set<string>();
  const groups: string[][] = [];
  for (const id of neighbors.keys()) {
    if (seen.has(id)) continue;
    const group = [id];
    seen.add(id);
    for (const v of group)
      for (const n of neighbors.get(v)!) {
        if (!seen.has(n)) {
          seen.add(n);
          group.push(n);
        }
      }
    groups.push(
      group.sort((a, b) => neighbors.get(b)!.size - neighbors.get(a)!.size),
    );
  }
  const stars = groups.filter((g) => g.length > 2);
  const pairs = groups.filter((g) => g.length <= 2);
  const compact = width < 510;
  const aspect = width / Math.max(1, height);
  const pairCols = Math.max(
    1,
    Math.min(
      pairs.length,
      Math.max(
        compact ? 1 : 3,
        Math.round(Math.sqrt((pairs.length * aspect) / 2)),
      ),
    ),
  );
  const pairRows = Math.ceil(pairs.length / pairCols);
  const starCols = Math.max(
    1,
    Math.min(stars.length, Math.ceil(Math.sqrt(stars.length * aspect * 0.92))),
  );
  const starRows = Math.ceil(stars.length / starCols);
  const extent = groups.reduce(
    (max, group) => Math.max(max, Math.sqrt(group.length / 7)),
    1,
  );
  const starHeight = starRows * (compact ? 224 : 260) * extent;
  const pairMin = pairRows * (compact ? 68 : 90);
  const w = Math.max(
    width,
    starCols * (compact ? 242 : 304) * extent,
    pairCols * 228 + 40,
  );
  const h = Math.max(height, starHeight + pairMin);
  const pairHeight = (h * pairMin) / (starHeight + pairMin);
  const dots: Node[] = [];
  function place(
    id: string,
    x: number,
    y: number,
    above = false,
    overview = false,
  ) {
    const raw = nodes.get(id) ?? {
      id,
      name: id,
      type: "未链接",
      concept: null,
    };
    const ax = x - w / 2,
      ay = y - h / 2;
    dots.push({
      ...raw,
      name: nodes.get(id)?.display_name ?? raw.name,
      x: ax,
      y: ay,
      ax,
      ay,
      degree: neighbors.get(id)!.size,
      above,
      overview,
      color: color.get(raw.type) ?? "#768499",
    });
  }
  stars.forEach((group, i) => {
    const cw = w / starCols,
      ch = (h - pairHeight) / starRows;
    const x = cw * ((i % starCols) + 0.5),
      y = ch * (Math.floor(i / starCols) + 0.51);
    place(group[0], x, y, false, true);
    const leaves = group.length - 1;
    group.slice(1).forEach((id, k) => {
      const angle =
        (Math.PI * 2 * k) / leaves -
        Math.PI / 2 +
        (leaves % 2 ? 0 : Math.PI / leaves);
      place(
        id,
        x + Math.cos(angle) * cw * 0.335,
        y + Math.sin(angle) * ch * (compact ? 0.31 : 0.337),
        Math.sin(angle) < -0.28,
      );
    });
  });
  pairs.forEach((group, i) => {
    const cw = (w - 40) / pairCols,
      ch = pairHeight / pairRows;
    const x = 20 + cw * ((i % pairCols) + 0.5),
      y = h - pairHeight + ch * (Math.floor(i / pairCols) + 0.41);
    const dx = Math.min(111, cw * 0.24);
    place(group[0], x - dx, y, false, true);
    if (group[1]) place(group[1], x + dx, y);
  });
  const links: Edge[] = rows.map((r) => ({
    ...r,
    source: r.subject,
    target: r.object,
  }));
  return {
    data: { nodes: dots, links },
    scale: Math.min(1, width / w, Math.max(height - 20, 1) / h),
  };
}

function paintNode(
  n: Node,
  ctx: CanvasRenderingContext2D,
  active: boolean,
  scale: number,
) {
  const x = n.x!,
    y = n.y!,
    r = radius(n);
  ctx.save();
  const circle = (size: number, fill: string) => {
    ctx.beginPath();
    ctx.arc(x, y, size, 0, Math.PI * 2);
    ctx.fillStyle = fill;
    ctx.fill();
  };
  circle(r + (active ? 7 : 3), n.color + (active ? "30" : "14"));
  if (active) circle(r + 3.5, n.color);
  circle(r + 2, "white");
  circle(r, n.color);
  circle(2.7, "#ffffffed");
  if (scale > 0.54 || active || (n.overview && scale >= 0.24)) {
    const label = short(n.name, scale > 1.4 ? 24 : scale <= 0.54 ? 6 : 9);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font =
      (active || n.degree > 1 ? "600" : "500") +
      " " +
      nodeFontSize(scale) +
      "px " +
      font;
    const at = y + labelOffset(n, scale);
    ctx.strokeStyle = "#fbfcff";
    ctx.lineWidth = 4;
    ctx.lineJoin = "round";
    ctx.strokeText(label, x, at);
    ctx.fillStyle = active ? "#243fa4" : "#1f3149";
    ctx.fillText(label, x, at);
  }
  ctx.restore();
}

function paintLink(
  edge: Edge,
  ctx: CanvasRenderingContext2D,
  active: boolean,
  scale: number,
  pointer?: string,
) {
  const u = edge.source as Node,
    v = edge.target as Node;
  if (u.x == null || v.x == null) return;
  const dx = v.x - u.x,
    dy = v.y! - u.y!,
    d = Math.hypot(dx, dy);
  if (d < 1) return;
  const fraction =
    u.degree > v.degree ? 0.62 : u.degree < v.degree ? 0.38 : 0.5;
  const x = u.x + dx * fraction,
    y = u.y! + dy * fraction;
  const uncertain = edge.modality === "计划" || edge.modality === "推测";
  const negative = edge.polarity === "否定";
  const ink = negative ? "#bd453d" : active ? "#3159d5" : "#8c9db9";
  ctx.save();
  ctx.translate(u.x, u.y!);
  ctx.rotate(Math.atan2(dy, dx));
  const end = d - radius(v) - 4;
  ctx.lineWidth = pointer ? 12 : active ? 2.5 : 1.35;
  ctx.strokeStyle = pointer || ink;
  if ((negative || uncertain) && !pointer) ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(radius(u), 0);
  ctx.lineTo(end - 4, 0);
  ctx.stroke();
  ctx.fillStyle = pointer || ink;
  ctx.beginPath();
  ctx.moveTo(end, 0);
  ctx.lineTo(end - 7, -3.6);
  ctx.lineTo(end - 7, 3.6);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
  // Keep the selected predicate legible among many parallel or crossing edges.
  const crowded =
    scale < 1.2 &&
    ((u.degree > 1 && v.degree > 1) ||
      (edge.predicate.length > 4 && Math.max(u.degree, v.degree) >= 3) ||
      (d < 112 && (u.degree > 1 ? dy > 0 : v.degree > 1 && dy < 0)));
  if (((scale < 0.55 || crowded) && !active) || d < 56) return;
  ctx.save();
  const size = scale < 0.85 ? Math.min(25, Math.max(13, 9 / scale)) : 11.5;
  ctx.font = "500 " + size + "px " + font;
  const label = short(
    (negative
      ? "否·"
      : uncertain
        ? edge.modality === "计划"
          ? "拟·"
          : "推测·"
        : "") + edge.predicate,
    7,
  );
  const w = ctx.measureText(label).width + 10;
  ctx.fillStyle = pointer || (active ? ink : "#f3f6fb");
  ctx.beginPath();
  ctx.roundRect(x - w / 2, y - size / 2 - 4, w, size + 8, 5);
  ctx.fill();
  if (!pointer) {
    ctx.fillStyle = active ? "white" : negative ? ink : "#4b617f";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x, y + 0.2);
  }
  ctx.restore();
}

export default function GraphCanvas({
  rows,
  allRows,
  nodes,
  current,
  pick,
}: Props) {
  const host = useRef<HTMLDivElement>(null);
  const graph = useRef<ForceGraphMethods<Dot, Relation> | undefined>(undefined);
  const [[width, height], resize] = useState([0, 0]);
  const [revision, reset] = useState(0);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width: w, height: h } = entry.contentRect;
      if (w && h) resize([Math.floor(w), Math.floor(h)]);
    });
    observer.observe(host.current!);
    return () => observer.disconnect();
  }, []);
  const color = useMemo(() => palette(nodes, allRows), [nodes, allRows]);
  const { data, scale } = useMemo(
    () => layout(rows, nodes, color, width, height),
    [rows, nodes, color, width, height, revision],
  );
  const types = Array.from(new Set(data.nodes.map((n) => n.type)));
  const fitted = useRef<typeof data | null>(null);
  const fit = () => {
    if (!graph.current || fitted.current === data) return;
    fitted.current = data;
    graph.current.centerAt(0, 0);
    graph.current.zoom(scale);
  };
  useLayoutEffect(() => {
    const fg = graph.current;
    if (!fg) return;
    fg.d3Force("center", null);
    fg.d3Force("link")?.distance(114).strength(0.07);
    fg.d3Force("charge")?.strength(-80);
    fg.d3Force("components", (alpha) => {
      for (const node of data.nodes) {
        node.vx = (node.vx || 0) + (node.ax - node.x!) * alpha * 0.46;
        node.vy = (node.vy || 0) + (node.ay - node.y!) * alpha * 0.46;
      }
    });
  }, [data, scale]);
  function zoom(factor: number) {
    const fg = graph.current;
    if (fg) fg.zoom(Math.max(0.14, Math.min(6, fg.zoom() * factor)), 160);
  }
  function focusCurrent() {
    const fg = graph.current;
    const from = data.nodes.find((n) => n.id === current.subject);
    const to = data.nodes.find((n) => n.id === current.object);
    if (!fg || !from || !to) return;
    const k = Math.min(
      1.65,
      width / (Math.abs(from.x! - to.x!) + 180),
      height / (Math.abs(from.y! - to.y!) + 106),
    );
    fg.centerAt((from.x! + to.x!) / 2, (from.y! + to.y!) / 2, 200);
    fg.zoom(k, 200);
  }
  function choose(n: Node) {
    const connected = rows.filter(
      (r) => r.subject === n.id || r.object === n.id,
    );
    const idx = connected.findIndex((r) => r.id === current.id);
    if (connected.length) pick(connected[(idx + 1) % connected.length].id);
  }
  return (
    <div className="graph-scene">
      <div className="graph-scene-head">
        <div className="graph-legend">
          <strong>
            {data.nodes.length} 个实体 · {rows.length} 条关系
          </strong>
          {types.map((t) => (
            <span key={t}>
              <i style={{ backgroundColor: color.get(t) }} />
              {t}
            </span>
          ))}
        </div>
        <div className="graph-tools map-tools">
          <button
            title="放大图谱"
            aria-label="放大图谱"
            onClick={() => zoom(1.3)}
          >
            <Plus />
          </button>
          <button
            title="缩小图谱"
            aria-label="缩小图谱"
            onClick={() => zoom(1 / 1.3)}
          >
            <Minus />
          </button>
          <button
            title="聚焦当前关系"
            aria-label="聚焦当前关系"
            onClick={focusCurrent}
          >
            <Crosshair />
          </button>
          <button
            title="适应画布"
            aria-label="适应画布"
            onClick={() => graph.current?.zoomToFit(200, 54)}
          >
            <Maximize />
          </button>
          <button
            title="重置布局"
            aria-label="重置布局"
            onClick={() => reset((v) => v + 1)}
          >
            <RotateCcw />
          </button>
        </div>
      </div>
      <div
        className="graph-map"
        ref={host}
        role="img"
        aria-label={
          "关系图谱，" +
          data.nodes.length +
          " 个实体，" +
          rows.length +
          " 条关系，可使用下方按钮或关系列表逐条查看"
        }
      >
        {!!width && !!height && (
          <ForceGraph2D<Dot, Relation>
            ref={graph}
            width={width}
            height={height}
            graphData={data}
            onEngineTick={fit}
            cooldownTicks={85}
            d3AlphaDecay={0.08}
            minZoom={0.1}
            maxZoom={6}
            nodeLabel={(n) => escape(n.name + " · " + n.type)}
            linkLabel={(e) =>
              escape(e.predicate + " · " + e.polarity + " · " + e.modality)
            }
            nodeCanvasObject={(n, ctx, k) =>
              paintNode(
                n,
                ctx,
                n.id === current.subject || n.id === current.object,
                k,
              )
            }
            nodePointerAreaPaint={(n, c, ctx, k) => {
              ctx.fillStyle = c;
              ctx.beginPath();
              ctx.arc(n.x!, n.y!, radius(n) + 5, 0, 2 * Math.PI);
              ctx.fill();
              if (
                k <= 0.54 &&
                !n.overview &&
                n.id !== current.subject &&
                n.id !== current.object
              )
                return;
              const length =
                Math.min(k <= 0.54 ? 6 : 10, Array.from(n.name).length) *
                nodeFontSize(k);
              ctx.fillRect(
                n.x! - length / 2,
                n.y! + labelOffset(n, k) - nodeFontSize(k) / 2,
                length,
                nodeFontSize(k),
              );
            }}
            linkCanvasObject={(e, ctx, k) =>
              paintLink(e, ctx, e.id === current.id, k)
            }
            linkPointerAreaPaint={(e, c, ctx, k) =>
              paintLink(e, ctx, e.id === current.id, k, c)
            }
            onLinkClick={(e) => pick(e.id)}
            onNodeClick={choose}
            onNodeDragEnd={(n) => {
              n.ax = n.x!;
              n.ay = n.y!;
            }}
          />
        )}
      </div>
    </div>
  );
}
