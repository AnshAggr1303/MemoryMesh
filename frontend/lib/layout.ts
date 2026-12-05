import type { ViewEdge, ViewNode } from "./graph-view";

type P = { x: number; y: number };
const RING = 240; // entity → current facts
const STEP = 90; // distance between history rows
const SIDE = 75; // history zigzags between two columns, so a long chain stays short

// Current facts ring the entity; each one's history folds into a two-column zigzag outward.
// A fact that depends on another ("verified on") sits right beside it, so that edge stays short.
export async function layout(nodes: ViewNode[], edges: ViewEdge[]): Promise<Record<string, P>> {
  const root = nodes.find((n) => n.kind === "entity")?.id;
  const out: Record<string, P> = {};
  if (root) out[root] = { x: 0, y: 0 };

  const dependents = edges.filter((e) => e.label === "verified on");
  const dependent = new Set(dependents.map((e) => e.source));
  const children = new Map<string, string[]>();
  for (const e of edges) {
    if (e.id.startsWith("about|") || e.label === "verified on") continue;
    children.set(e.source, [...(children.get(e.source) ?? []), e.target]);
  }
  const tops = edges.filter((e) => e.id.startsWith("about|") && !dependent.has(e.target)).map((e) => e.target);

  tops.forEach((top, i) => {
    const a = (i / Math.max(tops.length, 1)) * 2 * Math.PI - Math.PI / 2;
    const u = { x: Math.cos(a), y: Math.sin(a) };
    const p = { x: -u.y, y: u.x };
    out[top] = { x: u.x * RING, y: u.y * RING };
    // Rows are wider than tall: space them by the direction they run in.
    const step = STEP + 70 * Math.abs(u.x);
    const side = SIDE + 65 * Math.abs(u.y);
    let level = [top];
    for (let d = 1; level.length; d++) {
      const next = level.flatMap((n) => children.get(n) ?? []).filter((n) => !(n in out));
      next.forEach((n, k) => {
        const along = RING + Math.ceil(d / 2) * step + Math.floor(k / 2) * step;
        const off = (d % 2 ? -1 : 1) * side * (k % 2 ? -1 : 1);
        out[n] = { x: u.x * along + p.x * off, y: u.y * along + p.y * off };
      });
      level = next;
    }
  });

  for (const e of dependents) {
    const near = out[e.target];
    if (near) out[e.source] = { x: near.x + 40, y: near.y + 100 };
  }
  // Anything unplaced (no edges yet) goes on the ring so it still shows.
  nodes.filter((n) => !(n.id in out)).forEach((n, i) => (out[n.id] = { x: RING * 1.6, y: i * STEP }));
  return out;
}
