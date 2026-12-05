"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Background,
  BaseEdge,
  EdgeLabelRenderer,
  getStraightPath,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { motion } from "motion/react";
import { useGraphStream } from "@/lib/events";
import { deriveView, factKind, type Kind, type ViewEdge, type ViewNode } from "@/lib/graph-view";
import { layout } from "@/lib/layout";
import { FactPanel } from "./fact-panel";
import { cn } from "@/lib/utils";

// Visual spec per node kind, from docs/ui/Main.dc.html.
const STYLE: Record<Kind, { d: number; fill: string; ring: string; text: string; strong: boolean }> = {
  entity: { d: 22, fill: "#1C1B18", ring: "transparent", text: "text-ink text-sm", strong: true },
  cur: { d: 20, fill: "#2B59C3", ring: "transparent", text: "text-ink text-sm", strong: true },
  stg: { d: 16, fill: "#2E8A63", ring: "transparent", text: "text-ink text-[13px]", strong: true },
  rev: { d: 16, fill: "#E0A526", ring: "transparent", text: "text-ink text-[13px]", strong: true },
  past: { d: 10, fill: "#F6F4EE", ring: "#B5B0A4", text: "text-[#8E8A80] text-[11.5px]", strong: false },
  rej: { d: 10, fill: "#F6F4EE", ring: "#C9707F", text: "text-[#B06070] text-[11.5px] line-through", strong: false },
};

// Edges meet at the dot, not at the node box.
const HANDLE = "!invisible !left-1/2 !top-[10px] !-translate-x-1/2 !-translate-y-1/2";

type FactData = ViewNode & { selected: boolean } & Record<string, unknown>;

function FactNode({ data }: NodeProps<Node<FactData>>) {
  const s = STYLE[data.kind];
  return (
    <motion.button
      initial={{ opacity: 0, scale: 0.6 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ type: "spring", stiffness: 260, damping: 22 }}
      aria-label={`${data.key} ${data.label}`}
      className="group relative flex w-[130px] flex-col items-center gap-1.5"
    >
      <Handle type="target" position={Position.Top} className={HANDLE} />
      <span
        className="rounded-full transition-shadow group-hover:shadow-[0_0_0_6px_rgba(43,89,195,.12)]"
        style={{
          width: s.d,
          height: s.d,
          background: s.fill,
          border: `1.5px solid ${s.ring}`,
          boxShadow: data.selected ? "0 0 0 3px #fff, 0 0 0 4.5px #1C1B18" : undefined,
        }}
      />
      <span className={cn("font-mono whitespace-nowrap", s.text, s.strong ? "font-semibold" : "")}>{data.label}</span>
      <span className="pointer-events-none absolute bottom-[calc(100%+8px)] left-1/2 z-20 flex -translate-x-1/2 translate-y-1 flex-col items-start gap-0.5 whitespace-nowrap rounded-lg bg-ink px-2.5 py-[7px] text-[#fbfaf6] opacity-0 transition group-hover:translate-y-0 group-hover:opacity-100">
        <span className="text-[11px] text-past">{data.key}</span>
        <span className="font-mono text-xs">{data.tip}</span>
      </span>
      <Handle type="source" position={Position.Top} className={HANDLE} />
    </motion.button>
  );
}

type LinkData = { label: string; kind: ViewEdge["kind"] };

function LabelledEdge({ id, sourceX, sourceY, targetX, targetY, data }: EdgeProps<Edge<LinkData>>) {
  const [path, lx, ly] = getStraightPath({ sourceX, sourceY, targetX, targetY });
  const kind = data?.kind ?? "link";
  const stroke = kind === "review" ? "#E0A526" : kind === "faint" ? "#D5D0C4" : "#8E8A80";
  const color = kind === "review" ? "#8A6400" : kind === "faint" ? "#8E8A80" : "#4A4740";
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        style={{ stroke, strokeWidth: kind === "faint" ? 1 : 1.4, strokeDasharray: kind === "review" ? "5 5" : undefined }}
      />
      <EdgeLabelRenderer>
        <span
          className="pointer-events-none absolute rounded-full bg-canvas px-1.5 py-px text-[11px] whitespace-nowrap"
          style={{ color, transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)` }}
        >
          {data?.label}
        </span>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { fact: FactNode };
const edgeTypes = { link: LabelledEdge };

function Canvas() {
  const graph = useGraphStream();
  const view = useMemo(() => deriveView(graph), [graph]);
  const [pos, setPos] = useState<Record<string, { x: number; y: number }>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const fact = selected ? graph.facts[selected] : undefined;
  const flow = useReactFlow();

  useEffect(() => {
    if (!view.nodes.length) return;
    let live = true;
    layout(view.nodes, view.edges).then((p) => {
      if (!live) return;
      setPos(p);
      requestAnimationFrame(() => flow.fitView({ padding: 0.2, duration: 400, maxZoom: 1.1 }));
    });
    return () => {
      live = false;
    };
  }, [view, flow]);

  const nodes: Node<FactData>[] = view.nodes
    .filter((n) => pos[n.id])
    .map((n) => ({
      id: n.id,
      type: "fact",
      position: pos[n.id],
      data: { ...n, selected: selected === n.id },
    }));
  const edges: Edge<LinkData>[] = view.edges
    .filter((e) => pos[e.source] && pos[e.target])
    .map((e) => ({ id: e.id, type: "link", source: e.source, target: e.target, data: { label: e.label, kind: e.kind } }));

  return (
    <>
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodeClick={(_, n) => setSelected(n.id in graph.facts ? n.id : null)} // entities have no panel
      onPaneClick={() => setSelected(null)}
      nodesDraggable={false}
      nodesConnectable={false}
      fitView
      fitViewOptions={{ padding: 0.2, maxZoom: 1.1 }}
      proOptions={{ hideAttribution: true }}
      className="!bg-transparent"
    >
      <Background className="!hidden" />
    </ReactFlow>
    {fact && <FactPanel key={fact.id} fact={fact} kind={factKind(fact)} onClose={() => setSelected(null)} />}
    </>
  );
}

function Legend() {
  const items = [
    ["#2B59C3", "current", false],
    ["#E0A526", "needs review", false],
    ["#F6F4EE", "past", true],
  ] as const;
  return (
    <div className="fixed bottom-[26px] left-5 z-10 flex gap-3.5 text-[11.5px] text-muted">
      {items.map(([c, t, ring]) => (
        <span key={t} className="flex items-center gap-[5px]">
          <span
            className="size-2 rounded-full"
            style={{ background: c, border: ring ? "1.5px solid #B5B0A4" : undefined }}
          />
          {t}
        </span>
      ))}
    </div>
  );
}

export function HomeGraph() {
  return (
    <div className="relative h-full w-full">
      <ReactFlowProvider>
        <Canvas />
      </ReactFlowProvider>
      <Legend />
    </div>
  );
}
