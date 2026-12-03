"use client";

import { useEffect, useReducer } from "react";
import { api } from "./api";
import {
  applyEvent,
  applySnapshot,
  emptyGraph,
  type GraphSnapshot,
  type GraphState,
  type StreamEvent,
} from "./graph-store";

const TYPES = ["fact.upserted", "edge.created", "edge.removed", "dispute.resolved", "propagation.applied"];

type Action = { kind: "event"; ev: StreamEvent } | { kind: "snapshot"; snap: GraphSnapshot };

function reduce(state: GraphState, a: Action): GraphState {
  return a.kind === "event" ? applyEvent(state, a.ev) : applySnapshot(state, a.snap);
}

// The stored graph loads first (the event buffer is empty after a server restart), then events
// apply on top; last_event_id=0 replays whatever the buffer still holds.
export function useGraphStream() {
  const [graph, dispatch] = useReducer(reduce, emptyGraph);
  useEffect(() => {
    let live = true;
    api
      .graph()
      .then((snap) => live && dispatch({ kind: "snapshot", snap }))
      .catch(() => {}); // the stream alone still works if the snapshot fails
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    const es = new EventSource(`${api.eventsUrl()}?last_event_id=0`);
    const onMsg = (m: MessageEvent) => dispatch({ kind: "event", ev: JSON.parse(m.data) as StreamEvent });
    TYPES.forEach((t) => es.addEventListener(t, onMsg));
    return () => es.close();
  }, []);
  return graph;
}
