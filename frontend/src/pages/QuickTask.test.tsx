// Quick Task: folder inspection, presets, the Codex network opt-in and the resumable launch.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QuickTaskPage } from "./QuickTaskPage";
import { ProjectsPage } from "./ProjectsPage";
import { resetSession } from "../api/client";
import { Wrap, fail, mockFetch, reply, session, type Handler } from "../test/mockApi";

beforeEach(() => { resetSession(); sessionStorage.clear(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const ref = (path: string) => ({ folder_id: "root", path });
const agent = (id: string, name: string, harness: string, owns: string[], profile: string) => ({
  id, name, level_id: "team", role: `${name} role`, harness, model: `${harness}-model`, cwd_folder_id: "root",
  owns: owns.map(ref), reads: [ref(".")], log_ids: ["main"], skills: [], log_duty: "member",
  invocation: "callable", launch_mode: "managed", permission_profile: profile,
});
const config = (agents: ReturnType<typeof agent>[]) => ({
  schema_version: 1,
  project: { id: "app", name: "App", root: "D:/work/app", timezone: "UTC", archived: false },
  folders: [{ id: "root", path: "D:/work/app" }],
  logs: [{ id: "main", folder_id: "root", relative_path: ".handoff", members: agents.map((a) => a.id) }],
  levels: [{ id: "team", label: "Team", order: 0 }],
  agents,
  call_policy: { mode: "orchestrated", allowed_edges: [], subagents: "disabled", max_parallel: 2, max_chain_depth: 8, max_calls_per_chain: 32, run_timeout_seconds: 3600, paid_model_fallback: false },
  guard_policy: { mode: "guarded", protected_paths: [ref(".git"), ref(".agents")], merge_by: "owner", pushes: "owner", review_before_merge: true, leases_enabled: false },
  rituals: [],
  retention: { output_days: 7, event_days: 7, capture_output: true, copy_provider_transcripts: false },
  adapter_options: { claude: {}, codex: {}, opencode: {}, gemini: {} },
});
const solo = (owns = ["src", "tests"]) => ({ id: "solo", label: "Solo", description: "One builder.", warnings: [], config: config([agent("builder", "Builder", "claude", owns, "member")]) });
const duo = {
  id: "duo", label: "Builder + Reviewer", description: "Two agents.", warnings: ["Member permissions provide workflow guards without OS isolation."],
  config: config([agent("builder", "Builder", "claude", ["src"], "member"), agent("reviewer", "Reviewer", "codex", ["tests"], "default")]),
};
const inspection = (over: object = {}) => ({
  root: "D:/work/app", suggested_id: "app", suggested_name: "App", top_level_entries: ["[slug]", "src", "tests"],
  warnings: ["Left [slug] unassigned. Glob characters may broaden harness edit rules.", "Legacy handoff storage found (CHATLOG.md). Review and migrate before applying."],
  has_handoff: false, presets: [solo(), duo], ...over,
});
const capabilities = {
  host_platform: "windows", default_shell: "powershell",
  adapters: ["claude", "codex", "opencode"].map((harness) => ({
    harness, availability: "available", version: "1", reason: null, modes: ["managed"], resume: true, live_delivery: false, attach: false, stop: true,
    guard_coverage: { tool_paths: "unsupported", shell_commands: "unknown", sandbox: "unknown", limitations: [`${harness} limit`] },
  })),
  permission_profiles: [{ id: "member", harness: "claude", label: "Member", description: "Owned-path edits only." }],
  global_max_parallel: 2, observed_at: "2026-12-24T00:00:00Z",
};
const record = (cfg: unknown, state = "draft") => ({ config: cfg, revision: "r1", applied_revision: state === "applied" ? "r1" : null, scaffold_state: state, event_cursor: "0" });
const change = (path: string, action: string, conflict_reason: string | null = null) => ({ path: ref(path), action, before_sha256: null, after_sha256: null, diff: action === "create" ? `+++ ${path}` : "", conflict_reason });
const preview = (id: string, rosterAction = "create") => ({
  preview_id: id, project_id: "app", revision: "r1", expires_at: "2026-12-24T12:00:00Z", can_apply: rosterAction !== "conflict", warnings: [],
  changes: [change(".agents/mas/project.json", "create"), change(".handoff/ROSTER.md", rosterAction, rosterAction === "conflict" ? "lacks a managed block" : null)],
});
const delivery = (state: string) => ({
  delivery_id: "d1", project_id: "app", agent_id: "builder", revision: "x", kind: "message", purpose: "task", state, reason: null,
  created_at: "2026-12-24T00:00:00Z", updated_at: "2026-12-24T00:00:00Z", thread_ref: { project_id: "app", log_id: "main", thread_id: "AGENT-007" },
  run_id: null, process_outcome: "not_started", thread_reply_observed: false, correlation_id: "c", parent_delivery_id: null, hop_count: 0, status_url: "/x",
});

const R = {
  inspect: "POST /api/v1/projects/inspect-folder", register: "POST /api/v1/projects", preview: "POST /api/v1/projects/app/preview",
  apply: "POST /api/v1/projects/app/apply", message: "POST /api/v1/projects/app/agents/builder/message",
};
function open(over: Record<string, Handler> = {}) {
  let registered: unknown = null;
  const calls = mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/capabilities": () => capabilities,
    [R.inspect]: () => reply(200, inspection()),
    [R.register]: (_u, init) => { registered = JSON.parse(String(init!.body)); return reply(201, record(registered), { ETag: '"r1"' }); },
    [R.preview]: () => reply(200, preview("pv1")),
    [R.apply]: () => reply(200, record(registered, "applied"), { ETag: '"r1"' }),
    [R.message]: () => reply(202, delivery("queued")),
    ...over,
  });
  render(<Wrap path="/projects/quick" route="/projects/quick"><QuickTaskPage /></Wrap>);
  return (route: string) => calls.filter((c) => `${c.method} ${c.url.pathname}` === route);
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const button = (name: string | RegExp) => screen.findByRole("button", { name });
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const keyOf = (c: { headers: Headers }) => c.headers.get("Idempotency-Key");
const card = (id: string) => within(screen.getByRole("group", { name: `Agent ${id}` }));

async function inspect(root = "D:\\work\\app\\") {
  type("Root folder", root);
  click("Inspect folder");
  await screen.findByRole("group", { name: "Presets" });
}
async function toPreview(task = "") {
  await inspect();
  click(/^Solo/);
  if (task) type(/^Message to/, task);
  click("Register and preview");
}
async function toApplied(task: string) {
  await toPreview(task);
  await waitFor(() => expect(screen.getByRole("button", { name: "Apply these files" })).toBeEnabled());
  click("Apply these files");
  await waitFor(() => expect(screen.getByRole("button", { name: "Send to Builder" })).toBeEnabled());
}

test("inspects a normalised folder and shows entries, glob and legacy warnings and the partial roster", async () => {
  const calls = open({ [R.inspect]: () => reply(200, inspection({ has_handoff: true, existing_roster: { invocation_mode: "mixed", members: [{ Name: "Fable", Owns: "frontend/" }] } })) });
  await inspect();
  expect(calls(R.inspect)[0].body).toEqual({ root: "D:/work/app" });
  expect(keyOf(calls(R.inspect)[0])).toMatch(/^[A-Za-z0-9_-]{8,}$/);
  expect(within(screen.getByRole("group", { name: "Top-level entries" })).getByText("[slug]")).toBeInTheDocument();
  expect(screen.getByText(/Left \[slug\] unassigned/)).toBeInTheDocument();
  expect(screen.getByText(/CHATLOG\.md/)).toBeInTheDocument();
  expect(screen.getByText(/partial draft/)).toBeInTheDocument();
  expect(screen.getByText("Fable")).toBeInTheDocument();
});

test("a network path is refused before any request", async () => {
  const calls = open();
  type("Root folder", "\\\\server\\share");
  click("Inspect folder");
  expect(await screen.findByRole("alert")).toHaveTextContent(/Network paths/);
  expect(calls(R.inspect)).toHaveLength(0);
});

test("a lost inspection answer is repeated with the same key; a refusal gets a new one", async () => {
  let n = 0;
  const calls = open({ [R.inspect]: () => { n += 1; if (n === 1) throw new TypeError("offline"); return n === 2 ? fail(422, "invalid_path") : reply(200, inspection()); } });
  type("Root folder", "/home/me/app");
  click("Inspect folder");
  await screen.findByText("offline");
  click("Inspect folder");
  await screen.findByText("invalid_path", { selector: "strong" });
  click("Inspect folder");
  await screen.findByRole("group", { name: "Presets" });
  const keys = calls(R.inspect).map(keyOf);
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[1]);
});

test("Codex starts without network, opts in explicitly, and loses the opt-in on a harness switch", async () => {
  const calls = open();
  await inspect();
  click(/^Builder \+ Reviewer/);
  const box = () => card("reviewer").getByRole("checkbox", { name: /outbound network access to any host/ });
  expect(box()).not.toBeChecked();
  expect(card("reviewer").getByText(/may not reach the local MAS service/)).toBeInTheDocument();
  expect(card("reviewer").getByText(/to any host, not just localhost/)).toBeInTheDocument();
  expect(card("builder").queryByRole("checkbox")).not.toBeInTheDocument();
  fireEvent.click(box());
  expect(box()).toBeChecked();
  expect(screen.getByText(/access to any host is on for: Reviewer/)).toBeInTheDocument();

  const harness = card("reviewer").getByLabelText("Harness");
  fireEvent.change(harness, { target: { value: "claude" } });
  fireEvent.change(harness, { target: { value: "codex" } });
  expect(box()).not.toBeChecked();
  fireEvent.click(box());

  click("Register and preview");
  await waitFor(() => expect(calls(R.register)).toHaveLength(1));
  const sent = calls(R.register)[0].body as ReturnType<typeof config>;
  expect(sent.agents.map((a) => a.permission_profile)).toEqual(["member", "member"]);
  expect(sent.guard_policy.protected_paths.map((r) => r.path)).toEqual([".git", ".agents"]);
});

test("an empty folder needs an owned path before launch", async () => {
  const calls = open({ [R.inspect]: () => reply(200, inspection({ top_level_entries: [], presets: [solo([])] })) });
  await inspect();
  click(/^Solo/);
  expect(screen.getByRole("button", { name: "Register and preview" })).toBeDisabled();
  fireEvent.change(card("builder").getByLabelText(/^Owns/), { target: { value: "src\nsrc\ndocs\n" } });
  expect(screen.getByRole("button", { name: "Register and preview" })).toBeEnabled();
  click("Register and preview");
  await waitFor(() => expect(calls(R.register)).toHaveLength(1));
  expect((calls(R.register)[0].body as ReturnType<typeof config>).agents[0].owns).toEqual([ref("src"), ref("docs")]);
});

test("runs all four steps and shows the real receipt and thread", async () => {
  const calls = open({ [R.message]: () => reply(202, delivery("awaiting_manual")) });
  await toApplied("Build the login page");
  expect(calls(R.preview)).toHaveLength(1);
  expect(calls(R.preview)[0].body).toBeUndefined();
  expect(calls(R.preview)[0].headers.get("If-Match")).toBe('"r1"');
  expect(calls(R.apply)[0].body).toEqual({ preview_id: "pv1" });
  expect(calls(R.apply)[0].headers.get("If-Match")).toBe('"r1"');
  expect(calls(R.message)).toHaveLength(0);
  click("Send to Builder");
  expect(await screen.findByText("awaiting_manual")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open AGENT-007" })).toHaveAttribute("href", "/threads/app/main/AGENT-007");
  expect(calls(R.message)[0].body).toEqual({ text: "Build the login page", log_id: "main" });
});

test("a ROSTER.md conflict is adopted only on request, with a new key and preview", async () => {
  const calls = open({ [R.preview]: (_u, init) => reply(200, init?.body ? preview("pv2", "update") : preview("pv1", "conflict")) });
  await toPreview();
  const adopt = await button("Adopt & manage ROSTER.md with MAS");
  expect(screen.getByRole("button", { name: "Apply these files" })).toBeDisabled();
  fireEvent.click(adopt);
  await screen.findByText("Preview pv2");
  const [first, second] = calls(R.preview);
  expect(second.body).toEqual({ adopt_roster: true });
  expect(keyOf(second)).not.toBe(keyOf(first));
  expect(screen.queryByRole("button", { name: /^Adopt/ })).not.toBeInTheDocument();
  click("Apply these files");
  await screen.findByText(/Files written/);
  expect(calls(R.apply)[0].body).toEqual({ preview_id: "pv2" });
});

test("503 apply_failed reconciles the same preview with a new key, also after a reload", async () => {
  let n = 0;
  const calls = open({ [R.apply]: () => (++n < 3 ? fail(503, "apply_failed", "Partial apply recorded") : reply(200, record(null, "applied"))) });
  await toPreview();
  await waitFor(() => expect(screen.getByRole("button", { name: "Apply these files" })).toBeEnabled());
  click("Apply these files");
  fireEvent.click(await button("Retry / Reconcile Apply"));
  await waitFor(() => expect(calls(R.apply)).toHaveLength(2));
  await button("Retry / Reconcile Apply");

  cleanup();
  render(<Wrap path="/projects/quick" route="/projects/quick"><QuickTaskPage /></Wrap>);
  fireEvent.click(await button("Retry / Reconcile Apply"));
  await screen.findByText(/Files written/);
  expect(calls(R.apply).map((c) => c.body)).toEqual([{ preview_id: "pv1" }, { preview_id: "pv1" }, { preview_id: "pv1" }]);
  expect(new Set(calls(R.apply).map(keyOf)).size).toBe(3);
  expect(calls(R.preview)).toHaveLength(1);
  expect(calls(R.register)).toHaveLength(1);
});

test("a revisit after Apply starts fresh without a task, and resumes when one was entered", async () => {
  const stored = () => sessionStorage.getItem("mas.quickTask.v1");
  const revisit = () => { cleanup(); render(<Wrap path="/projects/quick" route="/projects/quick"><QuickTaskPage /></Wrap>); };
  open();
  await toPreview();
  await screen.findByText("Preview pv1");
  revisit(); // not applied yet: the launch is still there
  await waitFor(() => expect(screen.getByRole("button", { name: "Apply these files" })).toBeEnabled());
  click("Apply these files");
  await screen.findByText(/Files written/);
  expect(screen.getAllByRole("link", { name: /agents/i })).toHaveLength(1);

  type("Message to Builder", "Later");
  revisit(); // applied, with a task that was not sent
  expect(screen.getByLabelText("Message to Builder")).toHaveValue("Later");

  type("Message to Builder", "");
  revisit();
  expect(screen.getByLabelText("Root folder")).toHaveValue("");
  expect(stored()).toBeNull();
});

test("an expired preview is replaced, not reconciled", async () => {
  const calls = open({ [R.apply]: () => fail(409, "preview_expired") });
  await toPreview();
  await waitFor(() => expect(screen.getByRole("button", { name: "Apply these files" })).toBeEnabled());
  click("Apply these files");
  await screen.findByText("preview_expired", { selector: "strong" });
  expect(screen.queryByRole("button", { name: "Retry / Reconcile Apply" })).not.toBeInTheDocument();
  click("Preview again");
  await waitFor(() => expect(calls(R.preview)).toHaveLength(2));
  expect(keyOf(calls(R.preview)[1])).not.toBe(keyOf(calls(R.preview)[0]));
});

test("409 uncertain never sends the message again, also after a reload", async () => {
  const calls = open({ [R.message]: () => fail(409, "uncertain", "Owner message appended but enqueue failed") });
  await toApplied("Do it");
  click("Send to Builder");
  const check = async () => {
    expect(await screen.findByRole("link", { name: "the project's threads" })).toHaveAttribute("href", "/threads/app");
    expect(screen.getByRole("link", { name: "the agents page" })).toHaveAttribute("href", "/agents/app");
    expect(screen.queryByRole("button", { name: /^Send to|^Check delivery/ })).not.toBeInTheDocument();
  };
  await check();
  cleanup();
  render(<Wrap path="/projects/quick" route="/projects/quick"><QuickTaskPage /></Wrap>);
  await check();
  expect(calls(R.message)).toHaveLength(1);
});

test("a message without an answer is checked with the identical request", async () => {
  let n = 0;
  const calls = open({ [R.message]: () => { if (++n === 1) throw new TypeError("connection lost"); return reply(202, delivery("queued")); } });
  await toApplied("Do it");
  click("Send to Builder");
  const again = await button("Check delivery");
  expect(screen.getByLabelText("Message to Builder")).toBeDisabled();
  fireEvent.click(again);
  await screen.findByText("queued");
  const [a, b] = calls(R.message);
  expect(b.body).toEqual(a.body);
  expect(keyOf(b)).toBe(keyOf(a));
});

test("a refused registration can be edited and retried with a new key", async () => {
  let n = 0;
  const calls = open({ [R.register]: (_u, init) => (++n === 1 ? fail(409, "project_exists") : reply(201, record(JSON.parse(String(init!.body))), { ETag: '"r1"' })) });
  await toPreview();
  await screen.findByText(/already registered/);
  click("Back to edit");
  expect(screen.getByLabelText("Project id")).toHaveValue("app");
  click("Register and preview");
  await screen.findByText("Preview pv1");
  expect(keyOf(calls(R.register)[1])).not.toBe(keyOf(calls(R.register)[0]));
});

describe("AI roster suggestion", () => {
  const SUGGEST = "POST /api/v1/projects/suggest-roster";
  const suggestion = (over: object = {}, agents = [agent("ada", "Ada", "claude", ["src"], "member"), agent("rex", "Rex", "codex", ["tests"], "member")]) => {
    const rationale = "Ada builds, Rex checks.";
    const warnings = ["Review the proposed roles."];
    return {
      provider: "claude", model: "claude-opus-5-5", sent_paths: ["src", "tests", "src/main.py"], rationale, warnings,
      preset: { id: "ai", label: "Suggested team", description: rationale, warnings, config: config(agents) }, ...over,
    };
  };
  const ask = () => screen.getByRole("button", { name: "Suggest with AI" });
  const consent = () => screen.getByRole("checkbox", { name: /I agree to send this data/ });
  async function openPanel(task = "Build the login page") {
    await inspect();
    fireEvent.click(screen.getByText("Suggest with AI (1 turn)"));
    if (task) type("Task description", task);
  }

  test("stays off until a task is described and consent is given, and says what is sent", async () => {
    const calls = open();
    expect(screen.queryByText("Suggest with AI (1 turn)")).toBeNull(); // only after an inspection
    await openPanel("");
    const sent = screen.getByRole("group", { name: "What is sent" });
    expect(sent).toHaveTextContent(/Claude Code \(claude\), model MAS default for claude/);
    expect(sent).toHaveTextContent(/the task description and up to 200 relative paths from D:\/work\/app, at most two levels deep/);
    expect(sent).toHaveTextContent(/no file contents/);
    expect(sent).toHaveTextContent(/\.git, \.handoff, \.agents, node_modules, \.venv/);
    expect(sent).toHaveTextContent(/Built-in tools and MCP servers are disabled/);
    type("Suggestion model (optional)", "claude-sonnet-5-6");
    expect(sent).toHaveTextContent(/model claude-sonnet-5-6/);

    expect(ask()).toBeDisabled();
    fireEvent.click(consent());
    expect(ask()).toBeDisabled(); // no task yet
    type("Task description", "   ");
    expect(ask()).toBeDisabled();
    type("Task description", "x".repeat(4001));
    expect(ask()).toBeDisabled();
    expect(screen.getByText(/at most 4000 characters; this task has 4001/)).toBeInTheDocument();
    type("Task description", "Build it");
    expect(ask()).toBeEnabled();
    fireEvent.click(consent());
    expect(ask()).toBeDisabled();
    expect(calls(SUGGEST)).toHaveLength(0);
  });

  test("adds and selects the suggested preset, shows its origin, and launches it without Codex network", async () => {
    const calls = open({ [SUGGEST]: () => reply(200, suggestion()) });
    await openPanel();
    fireEvent.click(consent());
    fireEvent.click(ask());
    expect(await screen.findByRole("button", { name: /^Suggested team/ })).toHaveAttribute("aria-pressed", "true");
    expect(calls(SUGGEST)[0].body).toEqual({ root: "D:/work/app", task: "Build the login page", consent: true, harness: "claude" });
    expect(keyOf(calls(SUGGEST)[0])).toMatch(/^[A-Za-z0-9_-]{8,}$/);

    const view = within(screen.getByRole("group", { name: "AI suggestion" }));
    expect(view.getByText("claude")).toBeInTheDocument();
    expect(view.getByText("claude-opus-5-5")).toBeInTheDocument();
    expect(view.getByText("Ada builds, Rex checks.")).toBeInTheDocument();
    expect(screen.getAllByText("Review the proposed roles.")).toHaveLength(1);
    fireEvent.click(view.getByText("3 relative paths sent"));
    expect(within(view.getByRole("list", { name: "Paths" })).getAllByRole("listitem").map((x) => x.textContent)).toEqual(["src", "tests", "src/main.py"]);

    expect(screen.getByRole("button", { name: /^Solo/ })).toHaveAttribute("aria-pressed", "false");
    expect(card("rex").getByRole("checkbox", { name: /outbound network access/ })).not.toBeChecked();
    expect(screen.getByLabelText("Message to Ada")).toHaveValue("Build the login page");
    click("Register and preview");
    await screen.findByText("Preview pv1");
    expect((calls(R.register)[0].body as ReturnType<typeof config>).agents.map((a) => a.permission_profile)).toEqual(["member", "default"]);
  });

  test("a second suggestion needs consent again, replaces the first and keeps the project edits", async () => {
    let n = 0;
    const calls = open({ [SUGGEST]: () => reply(200, ++n === 1 ? suggestion() : suggestion({}, [agent("ada", "Ada", "claude", ["tests"], "member")])) });
    await openPanel();
    fireEvent.click(consent());
    fireEvent.click(ask());
    await screen.findByRole("button", { name: /^Suggested team/ });
    expect(consent()).not.toBeChecked();
    expect(ask()).toBeDisabled();
    fireEvent.click(consent());
    fireEvent.click(ask());
    type("Project name", "Renamed"); // while the request is running
    await waitFor(() => expect(screen.queryByRole("group", { name: "Agent rex" })).toBeNull());
    expect(card("ada").getByLabelText(/^Owns/)).toHaveValue("tests");
    expect(screen.getAllByRole("button", { name: /^Suggested team/ })).toHaveLength(1);
    expect(screen.getByLabelText("Project name")).toHaveValue("Renamed");
    expect(keyOf(calls(SUGGEST)[1])).not.toBe(keyOf(calls(SUGGEST)[0]));
  });

  test.each([
    [503, "adapter_disabled", /--real-adapters/],
    [422, "consent_required", null],
    [504, "adapter_timeout", null],
  ])("a %i %s is shown, and the next try uses a new key", async (status, code, hint) => {
    const calls = open({ [SUGGEST]: () => fail(status, code, `${code} message`) });
    await openPanel();
    fireEvent.click(consent());
    fireEvent.click(ask());
    expect(await screen.findByRole("alert")).toHaveTextContent(`${code} ${code} message`);
    if (hint) expect(screen.getByText(hint)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Suggested team/ })).toBeNull();
    fireEvent.click(ask());
    await waitFor(() => expect(calls(SUGGEST)).toHaveLength(2));
    expect(keyOf(calls(SUGGEST)[1])).not.toBe(keyOf(calls(SUGGEST)[0]));
    click(/^Solo/); // the presets still work
    expect(card("builder").getByLabelText("Name")).toHaveValue("Builder");
  });

  test("a lost answer is repeated with the same key, and a changed request is not", async () => {
    const calls = open({ [SUGGEST]: () => { throw new TypeError("offline"); } });
    await openPanel();
    fireEvent.click(consent());
    for (const n of [1, 2, 3]) {
      if (n === 3) type("Task description", "Something else");
      fireEvent.click(ask());
      await waitFor(() => expect(calls(SUGGEST)).toHaveLength(n));
      await waitFor(() => expect(ask()).toBeEnabled());
    }
    const [a, b, c] = calls(SUGGEST).map(keyOf);
    expect(b).toBe(a);
    expect(c).not.toBe(a);
  });

  test("an answer for a folder that is no longer selected is dropped", async () => {
    let release = (_r: Response) => {};
    open({ [SUGGEST]: () => new Promise<Response>((r) => { release = r; }) });
    await openPanel();
    fireEvent.click(consent());
    fireEvent.click(ask());
    await screen.findByRole("button", { name: "Asking..." });
    await inspect("D:/work/other");
    release(reply(200, suggestion()));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("group", { name: "AI suggestion" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Suggested team/ })).toBeNull();
  });
});

test("the project page offers the same ROSTER.md adoption", async () => {
  const calls = mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/projects/app": () => reply(200, record(solo().config), { ETag: '"r1"' }),
    [R.preview]: (_u, init) => reply(200, init?.body ? preview("pv2", "update") : preview("pv1", "conflict")),
  });
  render(<Wrap path="/projects/app" route="/projects/:projectId"><ProjectsPage /></Wrap>);
  fireEvent.click(await button("Preview generated files"));
  fireEvent.click(await button("Adopt & manage ROSTER.md with MAS"));
  await screen.findByText("Preview pv2");
  expect(screen.getByRole("button", { name: "Apply these changes" })).toBeEnabled();
  expect(calls.filter((c) => c.method === "POST").map((c) => c.body)).toEqual([undefined, { adopt_roster: true }]);
});

test("the projects list links to Quick Task", async () => {
  mockFetch({ "GET /api/v1/session": session, "GET /api/v1/projects": () => ({ items: [], next_cursor: null }) });
  render(<Wrap path="/projects" route="/projects"><ProjectsPage /></Wrap>);
  expect(screen.getByRole("link", { name: "+ Quick Task" })).toHaveAttribute("href", "/projects/quick");
  await screen.findByText(/No project registered yet/);
});
