// Phase 3 (AGENT-013): the resume command and the Owner terminal follow the service's host.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AgentsPage } from "./AgentsPage";
import { FakeEventSource, Wrap, agentView, hostCapabilities, mockFetch, projectRecord, session, type Handler } from "../test/mockApi";
import { resetSession } from "../api/client";
import type { Capabilities, ResumeWindowReceipt } from "../api/types";

const writeText = vi.fn(async (_text: string) => {});
beforeEach(() => {
  resetSession();
  sessionStorage.clear();
  writeText.mockClear();
  vi.stubGlobal("EventSource", FakeEventSource);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "clipboard");
});

const linux = hostCapabilities({ host_platform: "linux", default_shell: "posix" });
const ATTACH = "tmux -S /tmp/mas-ab12/s attach -t '$0'";

/** Renders the page from scratch (a fresh query cache, as after a reload) and opens one agent's panel. */
async function showPanel(name = "Alpha") {
  render(<Wrap path="/agents/p" route="/agents/:projectId"><AgentsPage /></Wrap>);
  return selectAgent(name);
}
async function selectAgent(name: string) {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(name) }));
  return within(await screen.findByRole("complementary", { name: `${name} panel` }));
}

async function openAgent(caps: Handler, cwd: string, receipt: Partial<ResumeWindowReceipt> = {}, status: () => object = () => ({})) {
  const agent = (id: string, name: string, over: object = {}) => {
    const v = agentView(id, name);
    return { ...v, status: { ...v.status, session_id: `s-${id}`, session_generation: 1, ...over }, capabilities: { ...v.capabilities, attach: true } };
  };
  const record = projectRecord();
  mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/capabilities": caps,
    "GET /api/v1/projects": () => ({ items: [], next_cursor: null }),
    "GET /api/v1/projects/p": () => ({ ...record, config: { ...record.config, folders: [{ id: "root", path: cwd }] } }),
    "GET /api/v1/projects/p/agents": () => ({ items: [agent("alpha", "Alpha", { session_id: "s-1", ...status() }), agent("beta", "Beta")], event_cursor: "0" }),
    "GET /api/v1/projects/p/calls": () => ({ items: [], next_cursor: null, event_cursor: "0" }),
    "POST /api/v1/projects/p/agents/alpha/resume-window": () => ({ opened: true, command: "claude", working_folder: cwd, ...receipt }),
    "POST /api/v1/projects/p/agents/alpha/wake": () => ({}),
  });
  return showPanel();
}

test("a tmux receipt shows its attach command, copies it and explains detaching", async () => {
  const panel = await openAgent(() => linux, "/work/p", { terminal_kind: "tmux_session", attach_command: ATTACH });
  expect(await panel.findByText("cd '/work/p' && claude --resume 's-1' --model 'm'")).toBeInTheDocument();
  expect(panel.getByText(/While its tmux session is live/)).toBeInTheDocument();
  fireEvent.click(panel.getByRole("button", { name: "Open in terminal" }));
  const note = within(await panel.findByRole("group", { name: "tmux session" }));
  expect(note.getByText(ATTACH)).toBeInTheDocument();
  expect(note.getByText(/Detaching from tmux .* keeps the session live\. Calls to Alpha wait until the harness exits/)).toBeInTheDocument();
  fireEvent.click(note.getByRole("button", { name: "Copy attach command" }));
  expect(await note.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(writeText.mock.calls).toEqual([[ATTACH]]);
  // the other copy button keeps its own state
  expect(panel.getByRole("button", { name: "Copy resume command" })).toBeInTheDocument();
  expect(panel.queryByText(/PowerShell|window/)).toBeNull();
});

test.each([
  [true, "Opened in a local terminal window; attach command kept below.", /No local terminal window/],
  [false, "No local terminal window was opened; attach manually with the command below.", /Opened in a local terminal window/],
])("a tmux receipt with gui_attached %s says so and keeps the attach command", async (gui_attached, shown, hidden) => {
  const panel = await openAgent(() => linux, "/work/p", { terminal_kind: "tmux_session", attach_command: ATTACH, gui_attached });
  fireEvent.click(await panel.findByRole("button", { name: "Open in terminal" }));
  const note = within(await panel.findByRole("group", { name: "tmux session" }));
  expect(note.getByText(shown)).toBeInTheDocument();
  expect(note.queryByText(hidden)).toBeNull();
  expect(note.getByText(ATTACH)).toBeInTheDocument();
  fireEvent.click(note.getByRole("button", { name: "Copy attach command" }));
  expect(await note.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(writeText.mock.calls).toEqual([[ATTACH]]);
});

describe("the attach command of an open terminal", () => {
  const before = { revision: "r1", reason: null };
  const opened = { revision: "r2", reason: "Owner terminal open" };
  const unsure = { revision: "r3", state: "unknown", reason: "Owner terminal reservation needs reconciliation after restart." };
  const closed = { revision: "r4", reason: null };
  let status: object;
  const start = async () => {
    status = before;
    const panel = await openAgent(() => linux, "/work/p", { terminal_kind: "tmux_session", attach_command: ATTACH }, () => status);
    fireEvent.click(await panel.findByRole("button", { name: "Open in terminal" }));
    expect(await panel.findByText(ATTACH)).toBeInTheDocument();
    return panel;
  };
  const reload = () => { cleanup(); return showPanel(); };

  test("survives another agent, a closed panel and a reload, and goes once the terminal has closed", async () => {
    await start();
    status = opened;
    const beta = await selectAgent("Beta");
    expect(beta.queryByText(ATTACH)).toBeNull();
    const alpha = await selectAgent("Alpha");
    expect(alpha.getByText(ATTACH)).toBeInTheDocument();
    fireEvent.click(alpha.getByRole("button", { name: "Close" }));
    expect(screen.queryByText(ATTACH)).toBeNull();
    expect((await selectAgent("Alpha")).getByText(ATTACH)).toBeInTheDocument();

    expect(await (await reload()).findByText(ATTACH)).toBeInTheDocument();
    // after a service restart nobody knows whether it closed, so the command stays
    status = unsure;
    expect(await (await reload()).findByText(ATTACH)).toBeInTheDocument();

    status = closed;
    expect((await reload()).queryByText(ATTACH)).toBeNull();
    expect(sessionStorage).toHaveLength(0);
  });

  test("goes from an open panel when the status says the terminal closed", async () => {
    const panel = await start();
    status = opened;
    fireEvent.click(panel.getByRole("button", { name: "Wake up" })); // refetches the agents
    expect(await panel.findByText("Owner terminal open")).toBeInTheDocument();
    expect(panel.getByText(ATTACH)).toBeInTheDocument();
    status = closed;
    fireEvent.click(panel.getByRole("button", { name: "Wake up" }));
    await waitFor(() => expect(panel.queryByText(ATTACH)).toBeNull());
    expect(sessionStorage).toHaveLength(0);
  });

  test("is dropped on return when the terminal closed before any status showed it open", async () => {
    await start();
    status = closed;
    expect((await reload()).queryByText(ATTACH)).toBeNull();
    expect(sessionStorage).toHaveLength(0);
  });
});

test.each<[string, Partial<ResumeWindowReceipt>]>([
  ["a window receipt", { terminal_kind: "window", attach_command: null }],
  ["an older receipt without terminal fields", {}],
])("on Windows, %s keeps the PowerShell window copy", async (_name, receipt) => {
  const panel = await openAgent(() => hostCapabilities(), "D:/p", receipt);
  expect(await panel.findByText("Set-Location -LiteralPath 'D:\\p'; claude --resume 's-1' --model 'm'")).toBeInTheDocument();
  fireEvent.click(panel.getByRole("button", { name: "Open in terminal" }));
  expect(await panel.findByText(/Opened in a new PowerShell window in D:\/p/)).toBeInTheDocument();
  expect(panel.queryByText(/tmux/)).toBeNull();
  expect(panel.queryByRole("button", { name: "Copy attach command" })).toBeNull();
});

test("no command is offered before the host's shell is known", async () => {
  let release = (_c: Capabilities) => {};
  const pending = new Promise<Capabilities>((r) => { release = r; });
  const panel = await openAgent(() => pending, "/work/p");
  expect(await panel.findByRole("button", { name: "Open in terminal" })).toBeInTheDocument();
  expect(panel.queryByRole("button", { name: "Copy resume command" })).toBeNull();
  release(linux);
  expect(await panel.findByText(/^cd '\/work\/p' && claude/)).toBeInTheDocument();
});
