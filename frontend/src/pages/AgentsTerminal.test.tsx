// Phase 3 (AGENT-013): the resume command and the Owner terminal follow the service's host.
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { AgentsPage } from "./AgentsPage";
import { FakeEventSource, Wrap, agentView, hostCapabilities, mockFetch, projectRecord, session, type Handler } from "../test/mockApi";
import { resetSession } from "../api/client";
import type { Capabilities, ResumeWindowReceipt } from "../api/types";

const writeText = vi.fn(async (_text: string) => {});
beforeEach(() => {
  resetSession();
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

async function openAgent(caps: Handler, cwd: string, receipt: Partial<ResumeWindowReceipt> = {}) {
  const v = agentView("alpha", "Alpha");
  const agent = { ...v, status: { ...v.status, session_id: "s-1", session_generation: 1 }, capabilities: { ...v.capabilities, attach: true } };
  const record = projectRecord();
  mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/capabilities": caps,
    "GET /api/v1/projects": () => ({ items: [], next_cursor: null }),
    "GET /api/v1/projects/p": () => ({ ...record, config: { ...record.config, folders: [{ id: "root", path: cwd }] } }),
    "GET /api/v1/projects/p/agents": () => ({ items: [agent], event_cursor: "0" }),
    "GET /api/v1/projects/p/calls": () => ({ items: [], next_cursor: null, event_cursor: "0" }),
    "POST /api/v1/projects/p/agents/alpha/resume-window": () => ({ opened: true, command: "claude", working_folder: cwd, ...receipt }),
  });
  render(<Wrap path="/agents/p" route="/agents/:projectId"><AgentsPage /></Wrap>);
  fireEvent.click(await screen.findByRole("button", { name: /Alpha/ }));
  return within(await screen.findByRole("complementary", { name: "Alpha panel" }));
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
