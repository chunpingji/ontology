import type { Item, Scene } from "./ontology-map";

export type Point = Item & {
  x: number;
  y: number;
  fx: number;
  fy: number;
  w: number;
  h: number;
};
export type Arc = Item & {
  source: string | Point;
  target: string | Point;
  bend: number;
  vertical?: boolean;
};
export function neighbourhood(scene: Scene, chosen?: Item) {
  if (!chosen) return scene;
  const keys = new Set(
    [chosen.id, chosen.sourceId, chosen.targetId].filter(Boolean),
  );
  const edges = scene.edges.filter(
    (e) => keys.has(e.sourceId) || keys.has(e.targetId),
  );
  const ids = new Set([
    chosen.id,
    ...edges.flatMap((e) => [e.sourceId, e.targetId]),
  ]);
  return { ...scene, edges, nodes: scene.nodes.filter((n) => ids.has(n.id)) };
}

// Reserve space for the concepts of each class. A disconnected class is still part of the ontology.
export function place(scene: Scene, width: number, height: number) {
  const nodes: Point[] = [],
    links: Arc[] = [];
  const byId = new Map(scene.nodes.map((n) => [n.id, n]));
  const degree = new Map<string, number>(),
    adjacent = new Map<string, Set<string>>(),
    leaves = new Map<string, Item[]>();
  const pairs = new Map<string, Item[]>();
  for (const e of scene.edges) {
    const s = e.sourceId!,
      t = e.targetId!;
    const key = JSON.stringify([s, t].sort());
    if (!pairs.has(key)) pairs.set(key, []);
    pairs.get(key)!.push(e);
    if (e.kind === "mapping") {
      if (!leaves.has(t)) leaves.set(t, []);
      leaves.get(t)!.push(byId.get(s)!);
    } else
      for (const [a, b] of [
        [s, t],
        [t, s],
      ]) {
        if (!adjacent.has(a)) adjacent.set(a, new Set());
        adjacent.get(a)!.add(b);
        degree.set(a, (degree.get(a) || 0) + 1);
      }
  }
  for (const pair of pairs.values())
    pair.forEach((e, i) => {
      const s = e.sourceId!,
        t = e.targetId!;
      links.push({
        ...e,
        source: s,
        target: t,
        bend:
          s === t
            ? 64 + i * 36
            : (i - (pair.length - 1) / 2) * 47 * (s < t ? 1 : -1),
      });
    });
  const point = (n: Item, x: number, y: number, w = 160) => {
    nodes.push({
      ...n,
      x,
      y,
      fx: x,
      fy: y,
      w: n.kind === "concept" ? 124 : w,
      h: n.kind === "concept" ? 30 : 38,
    });
  };
  const core = scene.nodes
    .filter(
      (n) => n.kind !== "concept" && (degree.has(n.id) || leaves.has(n.id)),
    )
    .sort((a, b) => (degree.get(b.id) || 0) - (degree.get(a.id) || 0));
  const outer = new Set([...leaves.values()].flat().map((n) => n.id));
  const loose = scene.nodes.filter(
    (n) => !degree.has(n.id) && !leaves.has(n.id) && !outer.has(n.id),
  );
  const positions = new Map<string, number>();
  const columns: [Item[], Item[]] = [[], []],
    load = [0, 0];
  const rowHeight = (n: Item) =>
    Math.max(
      adjacent.get(n.id)?.has(n.id) ? 166 : 58,
      (leaves.get(n.id)?.length || 0) * 36 + 8,
    );
  const seen = new Set<string>();
  // Place neighbours across the predicate label lane; keep disconnected components aligned.
  for (const start of core) {
    if (seen.has(start.id)) continue;
    const cluster = [start];
    seen.add(start.id);
    for (const n of cluster) {
      const peer = [...(adjacent.get(n.id) || [])].find((id) =>
        positions.has(id),
      );
      const primary = scene.edges.find(
        (e) =>
          e.kind !== "mapping" && (e.targetId === n.id || e.sourceId === n.id),
      );
      const side = peer
        ? 1 - positions.get(peer)!
        : load[0] === load[1]
          ? Number(primary?.targetId === n.id)
          : Number(load[0] > load[1]);
      columns[side].push(n);
      load[side] += rowHeight(n);
      positions.set(n.id, side);
      for (const id of adjacent.get(n.id) || [])
        if (!seen.has(id)) {
          seen.add(id);
          cluster.push(byId.get(id)!);
        }
    }
  }
  // A short relation with mapped concepts fits a phone vertically. Keep its
  // label between the two classes and its concepts in a separate column.
  const compact =
    width < 530 &&
    leaves.size > 0 &&
    core.length <= 2 &&
    links.filter((l) => l.kind !== "mapping").length <= 1;
  const span = compact
    ? core.reduce((h, n) => h + Math.max(108, rowHeight(n)), 0)
    : Math.max(...load, core.length ? 108 : 0);
  const wing = leaves.size ? 1 : 0;
  const portrait = width < 530 && (!wing || compact);
  const area = wing
    ? 1060
    : portrait
      ? 444
      : Math.min(960, Math.max(630, width - 72));
  if (compact) {
    let top = -span / 2;
    for (const n of columns.flat()) {
      const h = Math.max(108, rowHeight(n)),
        y = top + h / 2,
        group = leaves.get(n.id) || [];
      point(n, -102, y);
      group.forEach((leaf, j) =>
        point(leaf, 108, y + (j - (group.length - 1) / 2) * 36),
      );
      top += h;
    }
    for (const edge of links) edge.vertical = edge.kind !== "mapping";
  } else
    columns.forEach((col, k) => {
      if (!col.length) return;
      const per = (span - load[k]) / col.length;
      let top = -span / 2;
      for (const n of col) {
        const y = top + (rowHeight(n) + per) / 2;
        const sign = k ? 1 : -1,
          x =
            core.length === 1 && !wing
              ? 0
              : sign * (wing ? 205 : portrait ? 148 : area * 0.278);
        point(n, x, y, portrait ? 144 : 160);
        const group = leaves.get(n.id) || [];
        group.forEach((leaf, j) =>
          point(leaf, sign * 458, y + (j - (group.length - 1) / 2) * 36),
        );
        top += rowHeight(n) + per;
      }
    });
  if (loose.length) {
    const cols = Math.max(
      1,
      Math.min(
        loose.length,
        portrait
          ? 2
          : Math.max(
              core.length ? 4 : 2,
              Math.round(
                Math.sqrt(
                  ((loose.length * width) / Math.max(1, height)) * 0.54,
                ),
              ),
            ),
        Math.max(2, Math.floor(area / 154)),
      ),
    );
    const gap = portrait || wing || height < 390 ? 50 : 64;
    const count = Math.ceil(loose.length / cols);
    const xgap = Math.min(208, area / cols);
    const y0 = core.length ? span / 2 + 30 : (-(count - 1) * gap) / 2;
    loose.forEach((n, i) => {
      const r = Math.floor(i / cols);
      point(
        n,
        ((i % cols) - (Math.min(cols, loose.length - r * cols) - 1) / 2) * xgap,
        y0 + r * gap,
        Math.min(172, xgap - 12),
      );
    });
  }
  let minX = Infinity,
    maxX = -Infinity,
    minY = Infinity,
    maxY = -Infinity;
  for (const n of nodes) {
    minX = Math.min(minX, n.x - n.w / 2);
    maxX = Math.max(maxX, n.x + n.w / 2);
    minY = Math.min(minY, n.y - n.h / 2);
    maxY = Math.max(maxY, n.y + n.h / 2);
  }
  const lookup = new Map(nodes.map((n) => [n.id, n]));
  // Labels of different edges share the centre column. Separate them even when
  // several predicates have identical or reversed endpoints.
  const lane = links
    .flatMap((l) => {
      const a = lookup.get(l.sourceId!)!,
        b = lookup.get(l.targetId!)!;
      if (a.x === b.x || l.kind === "mapping") return [];
      const direction = Math.sign(b.x - a.x),
        centre = (a.y + b.y) / 2;
      return [{ l, direction, centre, y: centre + l.bend * direction }];
    })
    .sort((a, b) => a.y - b.y);
  for (let i = 1; i < lane.length; i++)
    lane[i].y = Math.max(lane[i].y, lane[i - 1].y + 34);
  if (lane.length) {
    lane[lane.length - 1].y = Math.min(lane[lane.length - 1].y, span / 2 - 12);
    for (let i = lane.length - 2; i >= 0; i--)
      lane[i].y = Math.min(lane[i].y, lane[i + 1].y - 34);
    for (const entry of lane)
      entry.l.bend = (entry.y - entry.centre) * entry.direction;
  }
  for (const l of links) {
    const a = lookup.get(l.sourceId!)!,
      b = lookup.get(l.targetId!)!;
    if (a === b) minY = Math.min(minY, a.y - l.bend - 21);
    else if (l.bend) {
      const y = (a.y + b.y) / 2 + l.bend * (a.x < b.x ? 1 : -1);
      minY = Math.min(minY, y - 18);
      maxY = Math.max(maxY, y + 18);
    }
  }
  for (const n of nodes) {
    n.fx = n.x -= (minX + maxX) / 2;
    n.fy = n.y -= (minY + maxY) / 2;
  }
  const scale = nodes.length
    ? Math.max(
        0.1,
        Math.min(
          1.13,
          (width - (portrait ? 18 : 40)) / (maxX - minX),
          (height - 38) / (maxY - minY),
        ),
      )
    : 1;
  return { data: { nodes, links }, scale };
}
