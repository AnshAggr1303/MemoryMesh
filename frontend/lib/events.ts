"use client";

import { useEffect, useReducer } from "react";
import { api } from "./api";
import { applyEvent, emptyGraph, type StreamEvent } from "./graph-store";

const TYPES = ["fact.upserted", "edge.created", "edge.removed", "dispute.resolved", "propagation.applied"];

// last_event_id=0 replays the whole ring buffer, so a fresh page load shows the graph so far.
export function useGraphStream() {
  const [graph, dispatch] = useReducer(applyEvent, emptyGraph);
  useEffect(() => {
    const es = new EventSource(`${api.eventsUrl()}?last_event_id=0`);
    const onMsg = (m: MessageEvent) => dispatch(JSON.parse(m.data) as StreamEvent);
    TYPES.forEach((t) => es.addEventListener(t, onMsg));
    return () => es.close();
  }, []);
  return graph;
}
