import type { AgentView, ProjectRecord } from "../api/types";

/** The members an Owner reply on this log may wake: the service rejects any other target. */
export const wakeTargets = (agents: AgentView[], logId: string) =>
  agents.filter((a) => a.config.log_duty === "member" && a.config.log_ids.includes(logId));

/** Why this agent cannot be woken now, or null. The service checks the target before it writes, so a
 *  bad choice would reject the whole answer (backend validate_target); mirror its checks here. */
export function wakeBlock(a: AgentView, project: Pick<ProjectRecord, "scaffold_state" | "applied_revision" | "revision"> | undefined): string | null {
  if (a.config.harness === "gemini") return "Gemini is planned, it cannot run yet";
  if (a.status.state === "unknown") return "session state unknown, reconcile it on the Agents page";
  if (a.config.launch_mode === "managed" && a.capabilities.availability !== "available") return `${a.config.harness} is not available here`;
  if (project && (project.scaffold_state !== "applied" || project.applied_revision !== project.revision)) return "project setup is not applied";
  if (a.status.queue_length >= 100) return "its queue is full";
  return null;
}
