import ELK from "elkjs/lib/elk.bundled.js";
import type { ViewEdge, ViewNode } from "./graph-view";

const elk = new ELK();
const SIZE: Record<string, [number, number]> = { entity: [130, 40], other: [130, 46] };

// Radial layout from the entity: current facts ring it, past facts trail outward.
export async function layout(nodes: ViewNode[], edges: ViewEdge[]): Promise<Record<string, { x: number; y: number }>> {
  const root = nodes.find((n) => n.kind === "entity")?.id;
  const res = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "radial",
      "elk.radial.radius": "150",
      "elk.spacing.nodeNode": "40",
      ...(root ? { "elk.radial.centerOnRoot": "true" } : {}),
    },
    children: nodes.map((n) => {
      const [width, height] = n.kind === "entity" ? SIZE.entity : SIZE.other;
      return { id: n.id, width, height };
    }),
    edges: edges.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  });
  return Object.fromEntries((res.children ?? []).map((c) => [c.id, { x: c.x ?? 0, y: c.y ?? 0 }]));
}
