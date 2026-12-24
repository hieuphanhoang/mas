import type { ReactNode } from "react";
import type { Preview } from "../api/types";
import { Pill } from "./ui";

const isRosterConflict = (c: Preview["changes"][number]) => c.action === "conflict" && /(^|\/)\.handoff\/ROSTER\.md$/.test(c.path.path);

/** The exact file effects of a preview. `adopted` says this preview already asked to adopt ROSTER.md. */
export function PreviewView({ pv, adopted, busy, onAdopt, children }: {
  pv: Preview;
  adopted: boolean;
  busy: boolean;
  onAdopt: () => void;
  children: ReactNode;
}) {
  const rosterConflict = pv.changes.some(isRosterConflict);
  return (
    <div className="panel">
      <div className="row row--between">
        <strong>Preview {pv.preview_id}</strong>
        <span className="muted">expires {new Date(pv.expires_at).toLocaleTimeString()}</span>
      </div>
      {pv.warnings.length > 0 && <ul className="note note--warn">{pv.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      <table className="table">
        <thead><tr><th>File</th><th>Action</th><th>Conflict</th></tr></thead>
        <tbody>
          {pv.changes.map((c, i) => (
            <tr key={i}>
              <td><code>{c.path.folder_id}:{c.path.path}</code></td>
              <td><Pill tone={c.action === "conflict" ? "bad" : c.action === "unchanged" ? "off" : "info"}>{c.action}</Pill></td>
              <td>{c.conflict_reason ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {pv.changes.filter((c) => c.diff).map((c, i) => (
        <details key={i}><summary><code>{c.path.path}</code></summary><pre className="md__code"><code>{c.diff}</code></pre></details>
      ))}
      {rosterConflict && (adopted ? (
        <div className="note note--bad small">ROSTER.md still conflicts after adoption. Fix the file by hand, then preview again.</div>
      ) : (
        <div className="note note--warn small">
          MAS does not manage the current ROSTER.md. Adopting replaces its invocation mode and Members table with this
          configuration and keeps your other notes. You see the new diff before anything is written.
          <div className="row"><button type="button" className="btn" disabled={busy} onClick={onAdopt}>Adopt &amp; manage ROSTER.md with MAS</button></div>
        </div>
      ))}
      <div className="row">{children}</div>
    </div>
  );
}
