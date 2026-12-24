import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "./client";
import type {
  AgentList,
  AgentStatus,
  CallList,
  CallRequest,
  Capabilities,
  Delivery,
  DiffTarget,
  FileContent,
  FileRev,
  FolderInspection,
  IndexSection,
  Inbox,
  InspectFolderRequest,
  LogIndex,
  LogList,
  MessageRequest,
  Preview,
  PreviewRequest,
  ProjectConfig,
  ProjectList,
  ProjectRecord,
  ReplyReceipt,
  ReplyRequest,
  RosterSuggestion,
  RunOutput,
  SuggestRosterRequest,
  ThreadDocument,
  ThreadRef,
  VcsCommits,
  VcsDiff,
  VcsStatus,
} from "./types";
import { WINDOW_MS, collectRecent } from "../lib/activity";

const enc = encodeURIComponent;
const p = (id: string) => `/projects/${enc(id)}`;

export const keys = {
  capabilities: ["capabilities"] as const,
  projects: ["projects"] as const,
  project: (id: string) => ["project", id] as const,
  agents: (id: string) => ["agents", id] as const,
  calls: (id: string, agent?: string) => ["calls", id, agent ?? ""] as const,
  recentCalls: (id: string) => ["calls", id, "", "recent"] as const,
  logs: (id: string) => ["logs", id] as const,
  index: (id: string, log: string, section: IndexSection) => ["index", id, log, section] as const,
  thread: (r: ThreadRef) => ["thread", r.project_id, r.log_id, r.thread_id] as const,
  inbox: ["inbox"] as const,
  output: (id: string, run: string, offset: string) => ["output", id, run, offset] as const,
  /** Prefix of every Git and file read of one folder: invalidate it to refresh a review. */
  vcs: (id: string, folder: string) => ["vcs", id, folder] as const,
};

export const useCapabilities = () =>
  useQuery({ queryKey: keys.capabilities, queryFn: async () => (await get<Capabilities>("/capabilities")).data, staleTime: 60_000 });

export const useProjects = () =>
  useQuery({ queryKey: keys.projects, queryFn: async () => (await get<ProjectList>("/projects?limit=100")).data });

export const useProject = (id: string | undefined) =>
  useQuery({
    queryKey: keys.project(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const r = await get<ProjectRecord>(p(id!));
      return { ...r.data, etag: r.etag ?? `"${r.data.revision}"` };
    },
  });

export const useAgents = (id: string | undefined) =>
  useQuery({ queryKey: keys.agents(id ?? ""), enabled: !!id, queryFn: async () => (await get<AgentList>(`${p(id!)}/agents`)).data });

export const useCalls = (id: string | undefined, agent?: string) =>
  useQuery({
    queryKey: keys.calls(id ?? "", agent),
    enabled: !!id,
    queryFn: async () => (await get<CallList>(`${p(id!)}/calls?limit=100${agent ? `&agent_id=${enc(agent)}` : ""}`)).data,
  });

/** Every project call made in the activity window, read page by page (bounded; see collectRecent). */
export const useRecentCalls = (id: string | undefined) =>
  useQuery({
    queryKey: keys.recentCalls(id ?? ""),
    enabled: !!id,
    queryFn: () => collectRecent(
      async (cursor) => (await get<CallList>(`${p(id!)}/calls?limit=100${cursor ? `&cursor=${enc(cursor)}` : ""}`)).data,
      Date.now() - WINDOW_MS,
    ),
  });

export const useLogs = (id: string | undefined) =>
  useQuery({ queryKey: keys.logs(id ?? ""), enabled: !!id, queryFn: async () => (await get<LogList>(`${p(id!)}/logs`)).data });

export const useLogIndex = (id: string | undefined, log: string | undefined, section: IndexSection) =>
  useQuery({
    queryKey: keys.index(id ?? "", log ?? "", section),
    enabled: !!id && !!log,
    queryFn: async () => (await get<LogIndex>(`${p(id!)}/logs/${enc(log!)}/index?section=${section}&limit=100`)).data,
  });

export const useThread = (r: ThreadRef | undefined) =>
  useQuery({
    queryKey: r ? keys.thread(r) : ["thread", "none"],
    enabled: !!r,
    queryFn: async () => (await get<ThreadDocument>(`${p(r!.project_id)}/logs/${enc(r!.log_id)}/threads/${enc(r!.thread_id)}`)).data,
  });

export const useInbox = () =>
  useQuery({ queryKey: keys.inbox, queryFn: async () => (await get<Inbox>("/inbox?limit=100")).data, refetchInterval: 30_000 });

export const useRunOutput = (id: string, run: string | undefined, offset: string) =>
  useQuery({
    queryKey: keys.output(id, run ?? "", offset),
    enabled: !!run,
    queryFn: async () => (await get<RunOutput>(`${p(id)}/runs/${enc(run!)}/output?offset=${offset}&limit=100`)).data,
    // Output chunks are not in the SSE stream (contract): poll until eof, also when caught up.
    refetchInterval: (query) => (query.state.data?.eof ? false : 1500),
  });

// ---- Git and file review (Owner only) ---------------------------------------------------

/** A review must not change under the reader, and must not start from an old copy: nothing refetches
 *  by itself, and leaving a view drops it. Invalidate keys.vcs(...) to refresh. */
const REVIEW = { staleTime: Infinity, gcTime: 0, refetchOnReconnect: false, retry: false } as const;

const vcsPath = (id: string, folder: string, rest: string, query: Record<string, string | number | undefined> = {}) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined) q.set(k, String(v));
  const s = q.toString();
  return `${p(id)}/folders/${enc(folder)}/${rest}${s && `?${s}`}`;
};

export const useVcsStatus = (id: string | undefined, folder: string | undefined) =>
  useQuery({
    ...REVIEW,
    queryKey: [...keys.vcs(id ?? "", folder ?? ""), "status"],
    enabled: !!id && !!folder,
    queryFn: async () => (await get<VcsStatus>(vcsPath(id!, folder!, "vcs/status"))).data,
  });

export const useVcsDiff = (id: string | undefined, folder: string | undefined, target: DiffTarget, o: { commit?: string; path?: string; context?: number } = {}) =>
  useQuery({
    ...REVIEW,
    queryKey: [...keys.vcs(id ?? "", folder ?? ""), "diff", target, o.commit ?? "", o.path ?? "", o.context ?? 3],
    enabled: !!id && !!folder && (target !== "commit" || !!o.commit),
    queryFn: async () => (await get<VcsDiff>(vcsPath(id!, folder!, "vcs/diff", { target, commit: o.commit, path: o.path, context: o.context }))).data,
  });

export const useVcsCommits = (id: string | undefined, folder: string | undefined, limit = 20) =>
  useQuery({
    ...REVIEW,
    queryKey: [...keys.vcs(id ?? "", folder ?? ""), "commits", limit],
    enabled: !!id && !!folder,
    queryFn: async () => (await get<VcsCommits>(vcsPath(id!, folder!, "vcs/commits", { limit }))).data,
  });

export const useFileContent = (id: string | undefined, folder: string | undefined, path: string | undefined, rev: FileRev = "worktree") =>
  useQuery({
    ...REVIEW,
    queryKey: [...keys.vcs(id ?? "", folder ?? ""), "file", path ?? "", rev],
    enabled: !!id && !!folder && !!path,
    queryFn: async () => (await get<FileContent>(vcsPath(id!, folder!, "files/content", { path, rev }))).data,
  });

// ---- mutations -------------------------------------------------------------------------

export function useReplyAsOwner() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { ref: ThreadRef; body: ReplyRequest; key: string }) =>
      (await post<ReplyReceipt>(`${p(v.ref.project_id)}/logs/${enc(v.ref.log_id)}/threads/${enc(v.ref.thread_id)}/reply`, v.body, { idempotencyKey: v.key })).data,
    onSuccess: (_r, v) => {
      void qc.invalidateQueries({ queryKey: keys.inbox });
      void qc.invalidateQueries({ queryKey: keys.thread(v.ref) });
      void qc.invalidateQueries({ queryKey: ["index", v.ref.project_id, v.ref.log_id] });
    },
  });
}

/** Read-only folder snapshot. Reuse the key to repeat one request; a new key takes a new snapshot. */
export function useInspectFolder() {
  return useMutation({
    mutationFn: async (v: { root: string; key: string }) =>
      (await post<FolderInspection>("/projects/inspect-folder", { root: v.root } satisfies InspectFolderRequest, { idempotencyKey: v.key })).data,
  });
}

/** One model turn that drafts a team; registers nothing. Repeating a key never starts a second turn. */
export function useSuggestRoster() {
  return useMutation({
    mutationFn: async (v: { body: SuggestRosterRequest; key: string }) =>
      (await post<RosterSuggestion>("/projects/suggest-roster", v.body, { idempotencyKey: v.key })).data,
  });
}

export function useCreateProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { config: ProjectConfig; key: string }) => {
      const r = await post<ProjectRecord>("/projects", v.config, { idempotencyKey: v.key });
      return { ...r.data, etag: r.etag ?? `"${r.data.revision}"` };
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.projects }),
  });
}

export function useUpdateProject(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { config: ProjectConfig; etag: string; key: string }) =>
      (await put<ProjectRecord>(p(id), v.config, { ifMatch: v.etag, idempotencyKey: v.key })).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.project(id) });
      void qc.invalidateQueries({ queryKey: keys.projects });
    },
  });
}

export function usePreviewProject(id: string) {
  return useMutation({
    mutationFn: async (v: { etag: string; key: string; adoptRoster?: boolean }) => {
      const body: PreviewRequest | undefined = v.adoptRoster ? { adopt_roster: true } : undefined;
      return (await post<Preview>(`${p(id)}/preview`, body, { ifMatch: v.etag, idempotencyKey: v.key })).data;
    },
  });
}

export function useApplyProject(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { previewId: string; etag: string; key: string }) =>
      (await post<ProjectRecord>(`${p(id)}/apply`, { preview_id: v.previewId }, { ifMatch: v.etag, idempotencyKey: v.key })).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.project(id) });
      void qc.invalidateQueries({ queryKey: keys.projects });
    },
  });
}

export function useAgentAction(id: string) {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: keys.agents(id) });
    void qc.invalidateQueries({ queryKey: ["calls", id] });
  };
  const a = (agent: string, action: string) => `${p(id)}/agents/${enc(agent)}/${action}`;
  return {
    call: useMutation({ mutationFn: async (v: { agent: string; body: CallRequest; key: string }) => (await post<Delivery>(a(v.agent, "call"), v.body, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
    message: useMutation({ mutationFn: async (v: { agent: string; body: MessageRequest; key: string }) => (await post<Delivery>(a(v.agent, "message"), v.body, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
    wake: useMutation({ mutationFn: async (v: { agent: string; key: string }) => (await post<Delivery>(a(v.agent, "wake"), undefined, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
    stop: useMutation({ mutationFn: async (v: { agent: string; key: string }) => (await post<AgentStatus>(a(v.agent, "stop"), undefined, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
    resumeQueue: useMutation({ mutationFn: async (v: { agent: string; key: string; confirmStopped?: boolean }) => (await post<AgentStatus>(a(v.agent, "resume-queue"), v.confirmStopped ? { confirm_stopped: true } : undefined, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
    cancel: useMutation({ mutationFn: async (v: { call: string; key: string }) => (await post<Delivery>(`${p(id)}/calls/${enc(v.call)}/cancel`, undefined, { idempotencyKey: v.key })).data, onSuccess: invalidate }),
  };
}
