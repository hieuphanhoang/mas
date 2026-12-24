// Quick Task launch state. It is kept in this tab's sessionStorage and saved before each request, so a
// reload or a lost response resumes with the same Idempotency-Key instead of repeating a side effect.
import { ApiError, idempotencyKey } from "../api/client";
import type { Delivery, FolderPreset, ProjectConfig } from "../api/types";

export interface Launch {
  config: ProjectConfig;
  task: string;
  registerKey: string;
  previewKey: string;
  applyKey: string;
  messageKey: string;
  /** Set once registered. */
  projectId?: string;
  /** Current revision; missing after a revision conflict, until it is read again. */
  etag?: string;
  /** The Owner asked MAS to adopt ROSTER.md. */
  adopt: boolean;
  /** Preview whose apply was submitted and not yet confirmed: only this one can be reconciled. */
  applyId?: string;
  applied: boolean;
  /** The message was submitted and its outcome is not known yet: text and key are frozen. */
  sending: boolean;
  /** The service cannot tell whether the message was written: never submit it again. */
  uncertain: boolean;
  delivery?: Delivery;
}

export function newLaunch(config: ProjectConfig, task: string): Launch {
  return {
    config, task, adopt: false, applied: false, sending: false, uncertain: false,
    registerKey: idempotencyKey(), previewKey: idempotencyKey(), applyKey: idempotencyKey(), messageKey: idempotencyKey(),
  };
}

const STORE = "mas.quickTask.v1";

export function saveLaunch(l: Launch | null) {
  try {
    if (l) sessionStorage.setItem(STORE, JSON.stringify(l));
    else sessionStorage.removeItem(STORE);
  } catch { /* storage blocked: the launch still works, it just cannot survive a reload */ }
}

/** Nothing is left to resume: the task was delivered, or the files are applied and no task was entered. */
const finished = (l: Launch) => !!l.delivery || (l.applied && !l.task.trim() && !l.sending && !l.uncertain);

/** An unfinished launch of this tab. A finished one is cleared, so the page starts fresh. */
export function loadLaunch(): Launch | null {
  try {
    const l = JSON.parse(sessionStorage.getItem(STORE) ?? "null") as Launch | null;
    if (!l || !finished(l)) return l;
  } catch { return null; }
  saveLaunch(null);
  return null;
}

/**
 * What a failed mutation tells us:
 *  - "unanswered": no verdict from the service (network, proxy, still in progress): repeat with the SAME key;
 *  - "uncertain":  the service itself cannot tell whether the side effect happened;
 *  - "rejected":   a recorded refusal; the same key would only replay it, so the next try needs a new key.
 */
export function outcome(e: unknown): "unanswered" | "uncertain" | "rejected" {
  if (!(e instanceof ApiError) || !e.body) return "unanswered";
  if (e.code === "uncertain" || e.code === "internal_error") return "uncertain";
  if (e.code === "operation_in_progress" || e.body.retryable) return "unanswered";
  return "rejected";
}

/** Apply refusals that make the preview useless; anything else reconciles the same preview_id. */
const STALE_PREVIEW = new Set(["preview_expired", "file_conflict", "apply_conflict", "revision_conflict", "not_found"]);
export const needsNewPreview = (e: unknown) => e instanceof ApiError && STALE_PREVIEW.has(e.code);

/** An editable draft from a preset: Codex always starts without network, .git and .agents are protected. */
export function draftFromPreset(preset: FolderPreset, project: Pick<ProjectConfig["project"], "id" | "name" | "timezone">): ProjectConfig {
  const c = preset.config;
  const kept = c.guard_policy.protected_paths;
  const missing = c.folders
    .flatMap((f) => [".git", ".agents"].map((path) => ({ folder_id: f.id, path })))
    .filter((r) => !kept.some((k) => k.folder_id === r.folder_id && k.path === r.path));
  return {
    ...c,
    project: { ...c.project, ...project },
    agents: c.agents.map((a) => (a.harness === "codex" ? { ...a, permission_profile: "default" } : a)),
    guard_policy: { ...c.guard_policy, protected_paths: [...kept, ...missing] },
  };
}

/** The first task goes to the first member that belongs to a log. */
export const leadAgent = (c: ProjectConfig) => c.agents.find((a) => a.log_duty === "member" && a.log_ids.length > 0);
