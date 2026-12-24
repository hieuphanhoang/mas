import type { ButtonHTMLAttributes, ReactNode } from "react";
import { ApiError } from "../api/client";
import type { AgentStatus, Freshness, ThreadStatus } from "../api/types";

/** A button in the house style: plain, primary (gradient) or danger. */
export function Button({ variant, className, ...rest }: { variant?: "primary" | "danger" | "ghost" } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button className={["btn", variant ? `btn--${variant}` : "", className ?? ""].filter(Boolean).join(" ")} {...rest} />;
}

/** The lamp family an agent state shows as: busy pulses, needs input blinks, idle glows. */
export type LampKind = "busy" | "needs_input" | "error" | "idle" | "offline" | "unknown";

export function lampKind(s: AgentStatus["state"]): LampKind {
  switch (s) {
    case "busy": case "starting": case "stopping": return "busy";
    case "needs_input": return "needs_input";
    case "error": return "error";
    case "idle": return "idle";
    case "unknown": return "unknown";
    default: return "offline";
  }
}

/** Status lamp. Decorative: the state is always also written next to it as text. */
export function Lamp({ state }: { state: AgentStatus["state"] }) {
  return <i className={`lamp lamp--${lampKind(state)}`} aria-hidden="true" />;
}

/** A large number with a small display-font caption, for the stats bars. */
export function Stat({ tone, value, label }: { tone?: "busy" | "needs" | "idle" | "off" | "ask"; value: ReactNode; label: string }) {
  return (
    <div className={`stat ${tone ? `stat--${tone}` : ""}`}>
      <b>{value}</b>
      <span>{label}</span>
    </div>
  );
}

export function Pill({ tone, children }: { tone: "ok" | "warn" | "bad" | "off" | "info"; children: ReactNode }) {
  return <span className={`pill pill--${tone}`}>{children}</span>;
}

export function StatusPill({ status }: { status: ThreadStatus | null }) {
  const tone = status === "open" ? "warn" : status === "answered" ? "info" : status === "blocked" ? "bad" : status === "closed" ? "ok" : "off";
  return <Pill tone={tone}>{status ?? "?"}</Pill>;
}

export function FreshnessNote({ f }: { f: Freshness }) {
  if (f.state === "current") return null;
  const tone = f.state === "stale" ? "warn" : "bad";
  return <Pill tone={tone}>{f.state}{f.reason ? `: ${f.reason}` : ""}</Pill>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError) {
    return (
      <div className="note note--bad" role="alert">
        <strong>{error.code}</strong> {error.body?.message}
        {error.body?.details?.length ? (
          <ul>{error.body.details.map((d, i) => <li key={i}><code>{d.location}</code> {d.message}</li>)}</ul>
        ) : null}
        {error.body?.request_id ? <span className="muted"> request {error.body.request_id}</span> : null}
      </div>
    );
  }
  return <div className="note note--bad" role="alert">{String((error as Error)?.message ?? error)}</div>;
}

/** " - " between two facts on one line: clearly spaced, and never the first thing on a wrapped line. */
export function Sep() {
  return <><span className="sep">{" -"}</span>{" "}</>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty muted">{children}</div>;
}

export function Loading() {
  return <div className="muted">Loading...</div>;
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { hour12: false });
}
