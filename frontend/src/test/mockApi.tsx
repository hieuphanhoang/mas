// Test helpers: a routed fetch mock and a wrapper with a fresh QueryClient and a router.
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { Capabilities, VcsDiff, VcsFile, VcsStatus } from "../api/types";

export type Handler = (url: URL, init?: RequestInit) => unknown;

export const reply = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

/** The contract's Error shape. */
export const fail = (status: number, code: string, message = code) =>
  reply(status, { code, message, details: [], request_id: "req1", retryable: false });

/** Routes "METHOD /path" (query ignored) to a handler returning a JSON body, or a full Response (see
 *  reply) for another status or an ETag. Records every call. */
export function mockFetch(routes: Record<string, Handler>) {
  const calls: { method: string; url: URL; body: unknown; headers: Headers }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://127.0.0.1");
    const method = (init?.method ?? "GET").toUpperCase();
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined, headers: new Headers(init?.headers) });
    const h = routes[`${method} ${url.pathname}`];
    if (!h) return new Response(JSON.stringify({ code: "not_found", message: url.pathname, details: [], request_id: "x", retryable: false }), { status: 404 });
    const out = await h(url, init);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out), { status: method === "POST" ? 202 : 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

/** EventSource is missing in jsdom; the agents page only needs it to exist. */
export class FakeEventSource {
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  constructor(public url: string) {}
  addEventListener() {}
  close() {}
}

export function Wrap({ path, route, children }: { path: string; route: string; children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path={route} element={children} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

/** An applied project with two folders: root (the project root) and web. */
export const projectRecord = (over: Record<string, unknown> = {}) => ({
  config: {
    schema_version: 1, project: { id: "p", name: "P", root: "D:/p", timezone: "UTC", archived: false },
    folders: [{ id: "root", path: "D:/p" }, { id: "web", path: "D:/web" }],
    logs: [{ id: "main", folder_id: "root", relative_path: ".handoff", members: [] }],
    levels: [], agents: [], rituals: [],
  },
  revision: "r1", applied_revision: "r1", scaffold_state: "applied", event_cursor: "0", ...over,
});

export const HEAD_SHA = "abcdef0123456789abcdef0123456789abcdef01";

/** A changed file as vcs/diff returns it; vcs/status sends the same shape with a null patch. */
export const vcsFile = (path: string, over: Partial<VcsFile> = {}): VcsFile => ({
  path, old_path: null, status: "modified", staged: false, unstaged: true, is_binary: false, is_lfs: false, truncated: false,
  owner_agent_ids: [], patch: `diff --git a/${path} b/${path}\n--- a/${path}\n+++ b/${path}\n@@ -1,2 +1,2 @@\n same\n-old ${path}\n+new ${path}\n`, ...over,
});

export const vcsStatus = (files: VcsFile[], folder = "root", over: Partial<VcsStatus> = {}): VcsStatus => ({
  folder_id: folder, head_sha: HEAD_SHA, branch: "main", files: files.map((f) => ({ ...f, patch: null })), truncated: files.some((f) => f.truncated), ...over,
});

export const vcsDiff = (files: VcsFile[], digest: string | null, over: Partial<VcsDiff> = {}): VcsDiff => ({
  folder_id: "root", head_sha: HEAD_SHA, target: "head", files, truncated: files.some((f) => f.truncated),
  review_snapshot: { folder_id: "root", head_sha: HEAD_SHA, files: files.map((f) => f.path), digest }, ...over,
});

/** A Windows host unless told otherwise. */
export const hostCapabilities = (over: Partial<Capabilities> = {}): Capabilities => ({
  host_platform: "windows", default_shell: "powershell", adapters: [], permission_profiles: [], global_max_parallel: 2,
  observed_at: "2026-12-24T00:00:00Z", ...over,
});

export const session =() => ({ csrf_token: "csrf-test", expires_at: "2026-10-30T00:00:00Z" });

export function agentView(id: string, name: string) {
  return {
    config: {
      id, name, level_id: "members", role: `${name} role`, harness: "claude", model: "m", cwd_folder_id: "root",
      owns: [], reads: [], log_ids: ["main"], skills: [], log_duty: "member", invocation: "callable",
      launch_mode: "managed", permission_profile: "member",
    },
    status: {
      agent_id: id, revision: "r", state: "idle", observed_at: "2026-10-29T00:00:00Z", source: "supervisor",
      reason: null, queue_length: 0, queue_paused: false, session_id: null, session_generation: null, active_run_id: null,
    },
    capabilities: {
      harness: "claude", availability: "available", version: "x", reason: null, modes: ["managed"], resume: true,
      live_delivery: false, attach: false, stop: true,
      guard_coverage: { tool_paths: "unknown", shell_commands: "unknown", sandbox: "unknown", limitations: [] },
    },
  };
}
