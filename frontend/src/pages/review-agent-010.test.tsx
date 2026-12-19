// Regression tests for Codex's review of the control-room UI in AGENT-010 (#1 and #4; #3 is in
// styles/contrast.test.ts; #2 is the board container query in styles/base.css, which jsdom cannot lay out).
import { cleanup, render, screen } from "@testing-library/react";
import { AgentsPage } from "./AgentsPage";
import { ownerCount } from "../app/App";
import { FakeEventSource, Wrap, agentView, mockFetch, session } from "../test/mockApi";
import { resetSession } from "../api/client";
import type { Inbox } from "../api/types";

beforeEach(() => resetSession());
// unmount before the EventSource stub goes away: the live stream resubscribes on refetches
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const project = {
  config: {
    schema_version: 1, project: { id: "p", name: "P", root: "D:/p", timezone: "UTC", archived: false },
    folders: [{ id: "root", path: "D:/p" }], logs: [{ id: "main", folder_id: "root", relative_path: ".handoff", members: ["alpha", "beta"] }],
    levels: [{ id: "members", label: "Members", order: 0 }], agents: [], rituals: [],
  },
  revision: "r1", applied_revision: "r1", scaffold_state: "applied", event_cursor: "0",
};
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const delivery = (id: string, agent: string, min: number) => ({ delivery_id: id, agent_id: agent, created_at: ago(min), state: "completed", purpose: "task" });

function renderBoard(calls: (cursor: string | null) => unknown) {
  vi.stubGlobal("EventSource", FakeEventSource);
  mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/projects": () => ({ items: [], next_cursor: null }),
    "GET /api/v1/projects/p": () => project,
    "GET /api/v1/projects/p/agents": () => ({ items: [agentView("alpha", "Alpha"), agentView("beta", "Beta")], event_cursor: "0" }),
    "GET /api/v1/projects/p/calls": (url) => calls(url.searchParams.get("cursor")),
  });
  render(<Wrap path="/agents/p" route="/agents/:projectId"><AgentsPage /></Wrap>);
}

test("#1 a recent call behind 100 newer calls to another agent still shows on its lane", async () => {
  renderBoard((cursor) => cursor === null
    ? { items: Array.from({ length: 100 }, (_, i) => delivery(`b${i}`, "beta", 5)), next_cursor: "c2", event_cursor: "0" }
    : { items: [delivery("a1", "alpha", 60), delivery("b-old", "beta", 13 * 60)], next_cursor: "c3", event_cursor: "0" });
  expect(await screen.findByText(/^1 in 12h - last /)).toBeInTheDocument();
  expect(screen.getByText(/^100 in 12h - last /)).toBeInTheDocument();
  expect(screen.queryByText("no calls yet")).not.toBeInTheDocument();
});

test("#1 a failed call read never claims an agent has no calls", async () => {
  renderBoard(() => { throw new Error("boom"); });
  expect((await screen.findAllByText("call history unavailable")).length).toBe(2);
  expect(screen.queryByText("no calls yet")).not.toBeInTheDocument();
});

const inbox = (n: number, more: boolean, unreadable: number): Inbox => ({
  items: Array.from({ length: n }, () => ({}) as Inbox["items"][number]),
  next_cursor: more ? "next" : null,
  sources: Array.from({ length: unreadable }, (_, i) => ({
    project_id: "p", log_id: `log${i}`, folder_id: "root", members: [],
    freshness: { state: "unavailable" as const, observed_at: null, reason: "missing" },
  })),
});

test("#4 the owner count is a total only when every log and page was read", () => {
  expect(ownerCount(inbox(2, false, 0), false)).toMatchObject({ value: "2", label: "for the owner", partial: false });
  const unread = ownerCount(inbox(0, false, 1), false);
  expect(unread).toMatchObject({ value: "0+", label: "for the owner - logs unread", partial: true });
  expect(unread.title).toMatch(/1 log could not be read/);
  const capped = ownerCount(inbox(100, true, 0), false);
  expect(capped).toMatchObject({ value: "100+", partial: true });
  expect(capped.title).toMatch(/more than 100/);
  expect(ownerCount(undefined, true)).toMatchObject({ value: "?", label: "inbox unavailable" });
  expect(ownerCount(undefined, false)).toMatchObject({ value: "-", partial: false });
});
