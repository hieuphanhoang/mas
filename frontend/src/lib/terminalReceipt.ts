// The receipt of an open Owner terminal, kept in this tab's sessionStorage. A tmux session sits on a private
// socket, so its attach command exists nowhere else: it must survive closing the panel and a reload.
import { useEffect, useRef, useState } from "react";
import type { AgentStatus, ResumeWindowReceipt } from "../api/types";

interface Saved {
  receipt: ResumeWindowReceipt;
  /** Status revision known when the terminal opened; only a different one can say that it closed. */
  revision: string;
  /** The status has reported this terminal as open, so the next "not open" means closed. */
  seen: boolean;
}

const storeKey = (projectId: string, agentId: string) => `mas.terminal.v1/${projectId}/${agentId}`;

function read(key: string): Saved | null {
  try {
    const s = JSON.parse(sessionStorage.getItem(key) ?? "null") as Saved | null;
    return s?.receipt?.working_folder ? s : null;
  } catch { return null; }
}

function write(key: string, s: Saved | null) {
  try {
    if (s) sessionStorage.setItem(key, JSON.stringify(s));
    else sessionStorage.removeItem(key);
  } catch { /* storage blocked: the receipt still shows until the panel closes */ }
}

/** Open, or possibly still open: after a service restart the reason asks for reconciliation instead. */
export const terminalHeld = (s: Pick<AgentStatus, "reason">) => !!s.reason?.startsWith("Owner terminal");

/** The receipt to show for this agent, and the setter for a new one. Mount once per project and agent. */
export function useTerminalReceipt(projectId: string, status: AgentStatus) {
  const key = storeKey(projectId, status.agent_id);
  const [saved, setSaved] = useState(() => read(key));
  const restored = useRef(saved !== null);
  const latest = useRef(status);
  latest.current = status;

  const held = terminalHeld(status);
  // Right after opening, the status on screen can be older than the terminal: that is not a close.
  const closed = !!saved && !held && (saved.seen || (restored.current && saved.revision !== status.revision));

  useEffect(() => {
    if (!saved) return;
    const next = closed ? null : held && !saved.seen ? { ...saved, seen: true } : saved;
    if (next === saved) return;
    write(key, next);
    setSaved(next);
  }, [key, saved, closed, held]);

  const keep = (receipt: ResumeWindowReceipt) => {
    const next = { receipt, revision: latest.current.revision, seen: false };
    restored.current = false;
    write(key, next);
    setSaved(next);
  };
  return [closed ? null : saved?.receipt ?? null, keep] as const;
}
