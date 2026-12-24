// Phase 2 (AGENT-012): file review next to an Owner answer, and approval bound to a reviewed version.
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { InboxPage } from "./InboxPage";
import { HEAD_SHA, Wrap, agentView, fail, mockFetch, projectRecord, reply, session, vcsDiff, vcsFile, vcsStatus, type Handler } from "../test/mockApi";
import { resetSession } from "../api/client";
import type { DiffTarget, VcsFile } from "../api/types";

beforeEach(() => resetSession());
afterEach(() => vi.unstubAllGlobals());

const D1 = "1".repeat(64);
const D2 = "2".repeat(64);
const REPLY = "POST /api/v1/projects/p/logs/main/threads/ASK-001/reply";
const FOLDER = "GET /api/v1/projects/p/folders/root";

const summary = (id: string, title: string) => ({
  thread_ref: { project_id: "p", log_id: "main", thread_id: id }, title, type: "QUESTION", status: "open",
  from_name: "Alpha", to_name: "Owner", owes_reply: "Owner", updated_at: "2026-12-24T00:00:00Z", revision: `rev-${id}`, parse_errors: [],
});
const doc = (id: string, title: string, markdown: string) => ({
  metadata: summary(id, title), markdown, event_cursor: "0",
  freshness: { state: "current", observed_at: "2026-12-24T00:00:00Z", reason: null },
});
const receipt = () => reply(201, {
  reply_id: "x", thread_ref: summary("ASK-001", "").thread_ref, revision: "rev2", stamped_at: "2026-12-24T00:00:00Z",
  sync_state: "synced", wake_state: "not_requested", wake_delivery: null, reason: null,
});
function agent(id: string, name: string, config: object = {}, status: object = {}) {
  const v = agentView(id, name);
  return { ...v, config: { ...v.config, ...config }, status: { ...v.status, ...status } };
}

const files = [vcsFile("src/a.ts", { owner_agent_ids: ["alpha"] }), vcsFile("docs/b.md", { status: "untracked" })];

/** Opens ASK-001 in the inbox; `routes` replaces or adds to the default service. */
async function openAsk(routes: Record<string, Handler> = {}, markdown = "Please review `src/a.ts`.") {
  const calls = mockFetch({
    "GET /api/v1/session": session,
    "GET /api/v1/inbox": () => ({ items: [summary("ASK-001", "Question one"), summary("ASK-002", "Question two")], next_cursor: null, sources: [] }),
    "GET /api/v1/projects/p/logs/main/threads/ASK-001": () => doc("ASK-001", "Question one", markdown),
    "GET /api/v1/projects/p/logs/main/threads/ASK-002": () => doc("ASK-002", "Question two", "Second"),
    "GET /api/v1/projects/p": () => projectRecord(),
    "GET /api/v1/projects/p/agents": () => ({ items: [agent("alpha", "Alpha")], event_cursor: "0" }),
    [`${FOLDER}/vcs/status`]: () => vcsStatus(files),
    [`${FOLDER}/vcs/diff`]: (url) => vcsDiff(files, D1, { target: url.searchParams.get("target") as DiffTarget }),
    [REPLY]: receipt,
    ...routes,
  });
  const view = render(<Wrap path="/inbox" route="/inbox"><InboxPage /></Wrap>);
  fireEvent.click(await screen.findByRole("button", { name: /Question one/ }));
  await screen.findByPlaceholderText(/Short answers are fine/);
  return { calls, ...view };
}
const withFiles = (list: VcsFile[], digest: string | null = D1): Record<string, Handler> => ({
  [`${FOLDER}/vcs/status`]: () => vcsStatus(list),
  [`${FOLDER}/vcs/diff`]: () => vcsDiff(list, digest),
});
const answer = () => screen.getByPlaceholderText(/Short answers are fine/) as HTMLTextAreaElement;
const wakeSelect = () => screen.getByLabelText("Then wake") as HTMLSelectElement;
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const diffCalls = (calls: ReturnType<typeof mockFetch>) => calls.filter((c) => c.url.pathname.endsWith("/vcs/diff"));

test("unified and split diffs render repository text as text", async () => {
  const evil = "<img src=x onerror=alert(1)><script>alert(2)</script>";
  const { container } = await openAsk(withFiles([vcsFile("x.html", { patch: `--- a/x.html\n+++ b/x.html\n@@ -1,2 +1,2 @@\n top\n-plain\n+${evil}\n` })]));
  const unified = await screen.findByRole("table", { name: "x.html, unified diff" });
  expect(within(unified).getAllByRole("row").map((r) => r.textContent)).toEqual(["@@ -1,2 +1,2 @@", "11 top", "2-plain", `2+${evil}`]);
  fireEvent.click(button("Split"));
  const split = screen.getByRole("table", { name: "x.html, split diff" });
  // one row holds the removal and its replacement side by side
  expect(within(split).getAllByRole("row").map((r) => r.textContent)).toEqual(["@@ -1,2 +1,2 @@", "1 top1 top", `2-plain2+${evil}`]);
  expect(container.querySelector("img, script")).toBeNull();
});

test("labels say who a path is assigned to, and the filter shows the asker's paths", async () => {
  await openAsk();
  const list = await screen.findByRole("list", { name: "Changed files" });
  const [a, b] = within(list).getAllByRole("listitem");
  expect(a).toHaveTextContent("Assigned to Alpha");
  expect(b).toHaveTextContent("Outside declared owns");
  expect(b).toHaveTextContent("untracked");
  fireEvent.click(button("Asker's assigned paths"));
  expect(within(list).getAllByRole("listitem")).toHaveLength(1);
  // the snapshot still covers the hidden file, and says so
  expect(screen.getByRole("group", { name: "Version-bound approval" })).toHaveTextContent("covers 2 paths at HEAD abcdef0 including 1 file hidden by the filter");
});

test.each([
  ["a branch", { branch: "feature/x" }, "HEAD abcdef0 on feature/x - working tree 2 changed"],
  ["a detached HEAD", { branch: null }, "HEAD abcdef0 (detached HEAD) - working tree 2 changed"],
  ["a branch without commits", { branch: "main", head_sha: null }, "No commits yet on main - working tree 2 changed"],
  ["a bidi control in a branch name", { branch: "a\u202eb" }, "HEAD abcdef0 on a<U+202E>b - working tree 2 changed"],
])("the status line shows %s", async (_name, over, text) => {
  await openAsk({ [`${FOLDER}/vcs/status`]: () => vcsStatus(files, "root", over) });
  expect((await screen.findByText(/working tree \d/)).textContent).toContain(text);
});

test("a folder outside Git says so instead of looking like a clean repository", async () => {
  await openAsk({
    [`${FOLDER}/vcs/status`]: () => vcsStatus([], "root", { head_sha: null, branch: null }),
    [`${FOLDER}/vcs/diff`]: () => fail(422, "git_error"),
  });
  expect(await screen.findByText(/not a readable Git repository/)).toBeInTheDocument();
  expect(screen.queryByText(/No commits yet|detached HEAD/)).toBeNull();
});

test("every special file state has its own badge", async () => {
  await openAsk(withFiles([
    vcsFile("new.ts", { status: "renamed", old_path: "old.ts" }), vcsFile("logo.png", { is_binary: true, patch: null }), vcsFile("big.psd", { is_lfs: true }),
    vcsFile("clash.ts", { status: "conflicted" }), vcsFile("long.txt", { truncated: true }),
  ], null));
  const items = within(await screen.findByRole("list", { name: "Changed files" })).getAllByRole("listitem");
  expect(items[0]).toHaveTextContent("old.ts -> new.ts");
  ["renamed", "binary", "lfs", "conflicted", "truncated"].forEach((badge, i) => expect(within(items[i]).getByText(badge)).toBeInTheDocument());
  expect(screen.getByText("Binary file: there is no text diff.")).toBeInTheDocument();
});

test("the folder starts at the asker's working folder and can be changed", async () => {
  const web = { ...vcsDiff([vcsFile("app.tsx")], D2), folder_id: "web" };
  const { calls } = await openAsk({
    "GET /api/v1/projects/p/agents": () => ({ items: [agent("alpha", "Alpha", { cwd_folder_id: "web" })], event_cursor: "0" }),
    "GET /api/v1/projects/p/folders/web/vcs/status": () => vcsStatus([vcsFile("app.tsx")], "web"),
    "GET /api/v1/projects/p/folders/web/vcs/diff": () => web,
  });
  await screen.findByRole("region", { name: "Changes in app.tsx" });
  expect(calls.some((c) => c.url.pathname.includes("/folders/root/"))).toBe(false);
  fireEvent.change(screen.getByLabelText("Folder"), { target: { value: "root" } });
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
});

test("tabs pick the comparison and a commit loads its own diff", async () => {
  const sha = "c".repeat(40);
  const { calls } = await openAsk({ [`${FOLDER}/vcs/commits`]: () => ({ items: [{ sha, author: "Alpha", timestamp: "2026-12-24T00:00:00Z", subject: "Add a" }] }) });
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  fireEvent.click(button("Unstaged"));
  fireEvent.click(button("Staged"));
  fireEvent.click(button("Commits"));
  fireEvent.click(await screen.findByRole("button", { name: /Add a/ }));
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  expect(diffCalls(calls).map((c) => c.url.search)).toEqual(["?target=head", "?target=unstaged", "?target=staged", `?target=commit&commit=${sha}`]);
  expect(screen.getByText(/guards these files as they are now/)).toBeInTheDocument();
});

test("a full file opens as numbered text; binary and truncated content say so", async () => {
  let content: object = { content: "one\n<b>two</b>\n", is_binary: false, truncated: true };
  const { calls } = await openAsk({ [`${FOLDER}/files/content`]: (url) => ({ path: url.searchParams.get("path"), rev: url.searchParams.get("rev"), is_lfs: false, owner_agent_ids: ["alpha"], ...content }) });
  const file = await screen.findByRole("region", { name: "Changes in src/a.ts" });
  fireEvent.click(within(file).getByRole("button", { name: "Read full file" }));
  const table = await within(file).findByRole("table", { name: "src/a.ts, worktree" });
  expect(within(table).getAllByRole("row").map((r) => r.textContent)).toEqual(["1one", "2<b>two</b>"]);
  expect(within(file).getByText(/first 512 KiB/)).toBeInTheDocument();
  content = { content: null, is_binary: true, truncated: false };
  fireEvent.click(within(file).getByRole("button", { name: "At HEAD" }));
  expect(await within(file).findByText(/cannot be shown as text/)).toBeInTheDocument();
  expect(calls.filter((c) => c.url.pathname.endsWith("/files/content")).map((c) => c.url.search)).toEqual(["?path=src%2Fa.ts&rev=worktree", "?path=src%2Fa.ts&rev=HEAD"]);
});

test("a file chip in the thread reopens the pane at that file; an unchanged folder:path opens as a file", async () => {
  await openAsk({
    "GET /api/v1/projects/p/folders/web/vcs/status": () => fail(422, "git_error"),
    "GET /api/v1/projects/p/folders/web/vcs/diff": () => fail(422, "git_error"),
    "GET /api/v1/projects/p/folders/web/files/content": () => ({ path: "notes.md", rev: "worktree", content: "hello", is_binary: false, is_lfs: false, truncated: false, owner_agent_ids: [] }),
  }, "See `src/a.ts`, `src/unchanged.ts` and `web:notes.md`.");
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  expect(screen.queryByRole("button", { name: "src/unchanged.ts" })).toBeNull();
  fireEvent.click(button("Hide file review"));
  expect(screen.queryByRole("region", { name: "File review" })).toBeNull();
  fireEvent.click(button("src/a.ts"));
  await waitFor(() => expect(screen.getByRole("region", { name: "Changes in src/a.ts" })).toHaveFocus());
  fireEvent.click(button("web:notes.md"));
  await waitFor(() => expect(screen.getByRole("region", { name: "File notes.md" })).toHaveFocus());
  expect(await screen.findByText("hello")).toBeInTheDocument();
  expect(screen.getByText(/not a readable Git repository/)).toBeInTheDocument();
});

test("a reviewed approval sends the service's snapshot unchanged", async () => {
  const { calls } = await openAsk();
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  fireEvent.change(answer(), { target: { value: "ok" } });
  fireEvent.click(button("Insert reviewed approval"));
  expect(answer().value).toBe("ok\n\nApproved at HEAD abcdef0 (snapshot 111111111111)");
  fireEvent.click(button("Detach"));
  expect(answer().value).toBe("ok");
  fireEvent.click(button("Attach reviewed snapshot"));
  expect(answer().value).toBe("ok");
  fireEvent.click(button("Send answer"));
  await screen.findByText(/Recorded at/);
  const sent = calls.filter((c) => c.method === "POST");
  expect(sent.map((c) => c.body)).toEqual([{ body: "ok", expected_revision: "rev-ASK-001", review_snapshot: { folder_id: "root", head_sha: HEAD_SHA, files: ["src/a.ts", "docs/b.md"], digest: D1 } }]);
  // nothing is left over for a second answer
  expect(screen.queryByRole("group", { name: "Attached snapshot" })).toBeNull();
});

test("a truncated diff cannot be approved, but one complete file of it can", async () => {
  await openAsk({
    [`${FOLDER}/vcs/diff`]: (url) => (url.searchParams.get("path") ? vcsDiff([files[0]], D2) : vcsDiff(files, null, { truncated: true })),
  });
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  expect(button("Attach reviewed snapshot")).toBeDisabled();
  expect(button("Insert reviewed approval")).toBeDisabled();
  expect(screen.getByText(/This diff is truncated, so it cannot be approved/)).toBeInTheDocument();
  fireEvent.click(screen.getAllByRole("button", { name: "Review only this file" })[0]);
  await waitFor(() => expect(button("Attach reviewed snapshot")).toBeEnabled());
  expect(screen.getByRole("group", { name: "Version-bound approval" })).toHaveTextContent("covers 1 path ");
});

test("409 snapshot_changed asks for a new review and retries with a new idempotency key", async () => {
  let digest = D1;
  let release = () => {};
  let hold: Promise<void> | null = null;
  const { calls } = await openAsk({
    [`${FOLDER}/vcs/diff`]: () => (hold ? hold.then(() => vcsDiff(files, digest)) : vcsDiff(files, digest)),
    [REPLY]: (_url, init) => (JSON.parse(String(init?.body)).review_snapshot?.digest === D2 ? receipt() : fail(409, "snapshot_changed")),
  });
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  fireEvent.click(button("Insert reviewed approval"));
  fireEvent.click(button("Send answer"));
  await screen.findByText(/changed after your review/);
  // outdated: neither the old diff nor the old approval can be sent again
  expect(button("Send answer")).toBeDisabled();
  expect(button("Insert reviewed approval")).toBeDisabled();

  digest = D2;
  hold = new Promise((r) => { release = r; });
  const before = calls.length;
  fireEvent.click(button("Refresh diff"));
  expect(answer().value).toBe("");
  await waitFor(() => expect(calls.slice(before).map((c) => c.url.pathname.split("/vcs/")[1]).sort()).toEqual(["diff", "status"]));
  expect(button("Insert reviewed approval")).toBeDisabled(); // the old diff is still on screen
  release();
  await waitFor(() => expect(button("Insert reviewed approval")).toBeEnabled());
  expect(button("Send answer")).toBeDisabled(); // a new decision is needed first
  fireEvent.click(button("Insert reviewed approval"));
  expect(answer().value).toBe("Approved at HEAD abcdef0 (snapshot 222222222222)");
  fireEvent.click(button("Send answer"));
  await screen.findByText(/Recorded at/);
  const [first, second] = calls.filter((c) => c.method === "POST");
  expect((second.body as { review_snapshot: { digest: string } }).review_snapshot.digest).toBe(D2);
  expect(second.headers.get("Idempotency-Key")).not.toBe(first.headers.get("Idempotency-Key"));
});

test("a failed refresh does not leave the old diff approvable", async () => {
  let broken = false;
  await openAsk({ [`${FOLDER}/vcs/diff`]: () => (broken ? fail(503, "git_timeout", "Too slow") : vcsDiff(files, D1)) });
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  broken = true;
  fireEvent.click(button("Refresh"));
  await screen.findByText("git_timeout");
  expect(screen.queryByRole("button", { name: "Attach reviewed snapshot" })).toBeNull();
});

test("a refused answer gets a new key, a lost connection keeps it", async () => {
  let n = 0;
  const { calls } = await openAsk({
    [REPLY]: () => { n += 1; if (n === 1) throw new TypeError("network down"); return n === 2 ? fail(409, "revision_conflict", "Thread moved on") : receipt(); },
  });
  fireEvent.change(answer(), { target: { value: "ok" } });
  fireEvent.click(button("Send answer"));
  await screen.findByText("network down");
  fireEvent.click(button("Send answer"));
  await screen.findByText("revision_conflict");
  fireEvent.click(button("Send answer"));
  await screen.findByText(/Recorded at/);
  const [a, b, c] = calls.filter((x) => x.method === "POST").map((x) => x.headers.get("Idempotency-Key"));
  expect(b).toBe(a);
  expect(c).not.toBe(b);
});

test("Then wake offers only members of this log and disables those the service would refuse", async () => {
  const { calls } = await openAsk({
    "GET /api/v1/projects/p/agents": () => ({
      items: [
        agent("alpha", "Alpha"), agent("other", "Other log", { log_ids: ["side"] }), agent("helper", "Helper", { log_duty: "helper" }),
        agent("lost", "Lost", {}, { state: "unknown" }), agent("gem", "Gem", { harness: "gemini" }),
      ],
      event_cursor: "0",
    }),
  });
  await screen.findByText(/asked this and can be woken/);
  expect([...wakeSelect().options].map((o) => [o.value, o.disabled])).toEqual([["", false], ["alpha", false], ["lost", true], ["gem", true]]);
  expect(wakeSelect().options[1].textContent).toBe("Alpha (asked)");
  expect(wakeSelect().options[2].textContent).toMatch(/session state unknown/);
  expect(wakeSelect().options[3].textContent).toMatch(/Gemini is planned/);
  expect(wakeSelect().value).toBe("");
  fireEvent.change(answer(), { target: { value: "ok" } });
  fireEvent.click(button("Send answer"));
  await screen.findByText(/Recorded at/);
  expect(calls.find((c) => c.method === "POST")!.body).toEqual({ body: "ok", expected_revision: "rev-ASK-001" });
});

test("draft, snapshot and wake choice stay with their ASK", async () => {
  await openAsk();
  await screen.findByRole("region", { name: "Changes in src/a.ts" });
  fireEvent.click(button("Insert reviewed approval"));
  fireEvent.change(wakeSelect(), { target: { value: "alpha" } });
  expect(screen.getByRole("group", { name: "Attached snapshot" })).toBeInTheDocument();
  fireEvent.click(button(/Question two/));
  await screen.findByText("Second");
  expect(answer().value).toBe("");
  expect(wakeSelect().value).toBe("");
  expect(screen.queryByRole("group", { name: "Attached snapshot" })).toBeNull();
  fireEvent.click(button("Hide inbox list"));
  expect(screen.queryByRole("button", { name: /Question one/ })).toBeNull();
  expect(answer()).toBeInTheDocument();
});
