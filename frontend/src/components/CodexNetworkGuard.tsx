import type { AgentConfig } from "../api/types";

/** Codex runs without network until the Owner ticks this box; both consequences are stated up front. */
export function CodexNetworkGuard({ a, onChange }: { a: AgentConfig; onChange: (a: AgentConfig) => void }) {
  const on = a.permission_profile === "member";
  return (
    <div className={`note small ${on ? "note--bad" : "note--warn"}`}>
      <div><strong>default</strong> has no network, so <code>mas call</code> may not reach the local MAS service.</div>
      <div><strong>member</strong> enables outbound network access to any host, not just localhost.</div>
      <label className="check">
        <input type="checkbox" name={`${a.id}-network`} checked={on} onChange={(e) => onChange({ ...a, permission_profile: e.target.checked ? "member" : "default" })} />
        <span>Allow {a.name || "this agent"} outbound network access to any host (<code>member</code>)</span>
      </label>
    </div>
  );
}
