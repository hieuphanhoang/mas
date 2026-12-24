import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError, get, idempotencyKey } from "../api/client";
import { useAgentAction, useApplyProject, useCapabilities, useCreateProject, useInspectFolder, usePreviewProject } from "../api/queries";
import type { AgentConfig, Capabilities, ExistingRoster, FolderInspection, FolderPreset, Preview, ProjectConfig, ProjectRecord } from "../api/types";
import { CodexNetworkGuard } from "../components/CodexNetworkGuard";
import { PreviewView } from "../components/PreviewView";
import { ErrorNote, Pill, Sep } from "../components/ui";
import { LOCAL_ROOT_RE, ROOT_HELP, hasGlob, hints as computeHints, normalize, normalizeRoot, projectIdProblem, textToPathRefs, withHarness } from "../lib/projectConfig";
import { draftFromPreset, leadAgent, loadLaunch, needsNewPreview, newLaunch, outcome, saveLaunch, type Launch } from "../lib/quickTask";
import { DeliveryState } from "./AgentsPage";

const localTimezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** Folder -> preset -> optional first task -> launch. Presets are deterministic: no model is asked. */
export function QuickTaskPage() {
  const [launch, setLaunch] = useState<Launch | null>(loadLaunch);
  const current = useRef(launch);
  const [inspection, setInspection] = useState<FolderInspection | null>(null);
  const [presetId, setPresetId] = useState<string | null>(null);
  const [draft, setDraft] = useState<ProjectConfig | null>(launch?.config ?? null);
  const [task, setTask] = useState(launch?.task ?? "");
  const create = useCreateProject();

  const put = (l: Launch | null) => { current.current = l; saveLaunch(l); setLaunch(l); };
  const update = (patch: Partial<Launch>) => { if (current.current) put({ ...current.current, ...patch }); };

  const register = async () => {
    const l = current.current;
    if (!l) return;
    try {
      const r = await create.mutateAsync({ config: l.config, key: l.registerKey });
      update({ projectId: r.config.project.id, etag: r.etag });
    } catch (e) {
      if (outcome(e) !== "unanswered") update({ registerKey: idempotencyKey() });
    }
  };
  const restart = () => { put(null); create.reset(); setInspection(null); setPresetId(null); setDraft(null); setTask(""); };

  if (launch) {
    return (
      <section className="quick">
        <h1 className="h1">Quick Task <span className="muted">({launch.config.project.id})</span></h1>
        <p className="muted small"><code>{launch.config.project.root}</code><Sep />{launch.config.agents.map((a) => `${a.name} (${a.harness}, ${a.permission_profile})`).join(", ")}</p>
        <ol className="steps">
          <Step n={1} title="Register" state={launch.projectId ? "done" : create.isPending ? "working" : "waiting"}>
            {launch.projectId ? <span className="muted small">Registered as <Link to={`/projects/${launch.projectId}`}>{launch.projectId}</Link>.</span> : (
              <>
                <span className="muted small">Stores a draft in the service. No project file is written.</span>
                <ErrorNote error={create.error} />
                {create.error instanceof ApiError && create.error.code === "project_exists" && (
                  <div className="note note--warn small">This id or folder is already registered. Open it from <Link to="/projects">Projects</Link>, or go back and change the id or folder.</div>
                )}
                <div className="row">
                  <button type="button" className="btn btn--primary" disabled={create.isPending} onClick={() => void register()}>{create.error ? "Retry registration" : "Register"}</button>
                  <button type="button" className="btn" disabled={create.isPending} onClick={() => { create.reset(); put(null); }}>Back to edit</button>
                </div>
              </>
            )}
          </Step>
          {launch.projectId
            ? <RegisteredSteps key={launch.projectId} projectId={launch.projectId} launch={launch} update={update} onRestart={restart} />
            : <><Step n={2} title="Preview files" state="waiting" /><Step n={3} title="Apply" state="waiting" /><Step n={4} title="First task" state="waiting" /></>}
        </ol>
      </section>
    );
  }

  const choose = (p: FolderPreset, from: FolderInspection) => {
    const keep = draft?.project;
    setPresetId(p.id);
    setDraft(draftFromPreset(p, keep
      ? { id: keep.id, name: keep.name, timezone: keep.timezone }
      : { id: from.suggested_id, name: from.suggested_name, timezone: localTimezone() }));
  };
  const start = () => { if (draft) { create.reset(); put(newLaunch(normalize(draft), task)); void register(); } };

  return (
    <section className="quick">
      <div className="row row--between">
        <h1 className="h1">Quick Task</h1>
        <Link className="btn" to="/projects">Cancel</Link>
      </div>
      <p className="muted">Pick a folder and a team preset, then launch. Presets come from the folder's layout; no model is called until you send a task.</p>

      <h2 className="h2">1. Folder</h2>
      <InspectForm initialRoot={draft?.project.root ?? ""} onReset={() => { setInspection(null); setPresetId(null); setDraft(null); }} onResult={setInspection} />
      {inspection && <InspectionView i={inspection} />}

      {(inspection || draft) && (
        <>
          <h2 className="h2">2. Team</h2>
          {inspection && (inspection.presets.length === 0
            ? <div className="note note--warn">No preset fits this folder. <Link to="/projects/new">Register the project</Link> and configure it by hand.</div>
            : (
              <div className="presets" role="group" aria-label="Presets">
                {inspection.presets.map((p) => (
                  <button key={p.id} type="button" className={`preset ${presetId === p.id ? "preset--on" : ""}`} aria-pressed={presetId === p.id} onClick={() => choose(p, inspection)}>
                    <strong>{p.label}</strong>
                    <span className="muted small">{p.description}</span>
                    <span className="badges">{p.config.agents.map((a) => <span key={a.id} className="badge">{a.name}: {a.harness}</span>)}</span>
                  </button>
                ))}
              </div>
            ))}
        </>
      )}
      {draft && (
        <Configure key={presetId ?? "resumed"} draft={draft} setDraft={setDraft} entries={inspection?.top_level_entries ?? []}
          warnings={inspection?.presets.find((p) => p.id === presetId)?.warnings ?? []} task={task} setTask={setTask} onStart={start} />
      )}
    </section>
  );
}

// ---- stage 1: folder -----------------------------------------------------------------------

function InspectForm({ initialRoot, onReset, onResult }: { initialRoot: string; onReset: () => void; onResult: (i: FolderInspection) => void }) {
  const inspect = useInspectFolder();
  const [root, setRoot] = useState(initialRoot);
  const [key, setKey] = useState(() => idempotencyKey());
  const [invalid, setInvalid] = useState(false);
  const edit = (v: string) => { setRoot(v); setInvalid(false); setKey(idempotencyKey()); inspect.reset(); onReset(); };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const path = normalizeRoot(root);
    if (!LOCAL_ROOT_RE.test(path)) { setInvalid(true); return; }
    onReset();
    try {
      onResult(await inspect.mutateAsync({ root: path, key }));
      setKey(idempotencyKey()); // the next click asks for a new snapshot
    } catch (err) {
      if (outcome(err) !== "unanswered") setKey(idempotencyKey());
    }
  };
  return (
    <form className="form" onSubmit={submit}>
      <label className="field"><span>Root folder</span>
        <input name="root-folder" value={root} onChange={(e) => edit(e.target.value)} disabled={inspect.isPending} required placeholder="D:/projects/app or /home/me/app" />
      </label>
      {invalid && <div className="note note--bad small" role="alert">{ROOT_HELP}</div>}
      <ErrorNote error={inspect.error} />
      <div className="row">
        <button className="btn btn--primary" disabled={inspect.isPending}>{inspect.isPending ? "Inspecting..." : "Inspect folder"}</button>
        <span className="muted small">Reads the top level only. Nothing is registered or written.</span>
      </div>
    </form>
  );
}

function InspectionView({ i }: { i: FolderInspection }) {
  return (
    <div className="panel form">
      <div><strong>{i.suggested_name}</strong> <code>{i.root}</code> {i.has_handoff && <Pill tone="info">has .handoff</Pill>}</div>
      {i.top_level_entries.length === 0
        ? <div className="muted small">The folder has no working entries yet.</div>
        : <div className="badges" role="group" aria-label="Top-level entries">{i.top_level_entries.map((e) => <span key={e} className={`badge ${hasGlob(e) ? "badge--warn" : ""}`}>{e}</span>)}</div>}
      {i.warnings.length > 0 && <ul className="note note--warn small" aria-label="Folder warnings">{i.warnings.map((w, n) => <li key={n}>{w}</li>)}</ul>}
      {i.existing_roster && <RosterBanner r={i.existing_roster} />}
    </div>
  );
}

function RosterBanner({ r }: { r: ExistingRoster }) {
  const columns = [...new Set(r.members.flatMap((m) => Object.keys(m)))];
  return (
    <div className="note small" role="status">
      <strong>Existing ROSTER.md found - partial draft.</strong> Its members are shown for reference and are not copied into the presets.
      Match names and ownership below; the preview will ask before MAS manages the file. Invocation mode: {r.invocation_mode ?? "not set"}.
      {r.members.length > 0 && (
        <details>
          <summary>{r.members.length} listed member(s)</summary>
          <div className="matrix-wrap">
            <table className="table">
              <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{r.members.map((m, n) => <tr key={n}>{columns.map((c) => <td key={c}>{m[c] ?? ""}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}

// ---- stages 2 and 3: team and first task -----------------------------------------------------

function Configure({ draft, setDraft, entries, warnings, task, setTask, onStart }: {
  draft: ProjectConfig;
  setDraft: (c: ProjectConfig) => void;
  entries: string[];
  warnings: string[];
  task: string;
  setTask: (t: string) => void;
  onStart: () => void;
}) {
  const caps = useCapabilities();
  const hints = useMemo(() => computeHints(normalize(draft)), [draft]);
  const p = draft.project;
  const setProject = (patch: Partial<ProjectConfig["project"]>) => setDraft({ ...draft, project: { ...p, ...patch } });
  const setAgent = (a: AgentConfig) => setDraft({ ...draft, agents: draft.agents.map((x) => (x.id === a.id ? a : x)) });
  const owned = new Set(draft.agents.flatMap((a) => a.owns.map((o) => o.path)));
  const free = entries.filter((e) => !owned.has(e) && !hasGlob(e));
  const blockers = [
    projectIdProblem(p.id),
    !p.name.trim() && "Give the project a name.",
    !p.timezone.trim() && "Set a timezone.",
    draft.agents.some((a) => !a.name.trim() || !a.model.trim()) && "Every agent needs a name and a model.",
    !draft.agents.some((a) => a.owns.length) && "No agent owns a path yet. Add at least one, for example src; it does not have to exist.",
  ].filter((x): x is string => !!x);
  const networked = draft.agents.filter((a) => a.harness === "codex" && a.permission_profile === "member");
  const lead = leadAgent(draft);
  return (
    <>
      {warnings.length > 0 && <ul className="note note--warn small" aria-label="Preset warnings">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      <div className="grid2 agent-form">
        <label className="field"><span>Project id</span><input name="project-id" value={p.id} onChange={(e) => setProject({ id: e.target.value })} /></label>
        <label className="field"><span>Project name</span><input name="project-name" value={p.name} onChange={(e) => setProject({ name: e.target.value })} /></label>
        <label className="field"><span>Timezone</span><input name="project-timezone" value={p.timezone} onChange={(e) => setProject({ timezone: e.target.value })} /></label>
      </div>
      <div className="cards">
        {draft.agents.map((a) => <AgentCard key={a.id} a={a} free={free} caps={caps.data} onChange={setAgent} />)}
      </div>
      <p className="muted small">Protected from every agent: {draft.guard_policy.protected_paths.map((r) => r.path).join(", ")}.</p>

      <h2 className="h2">3. First task (optional)</h2>
      <label className="field"><span>Message to {lead?.name ?? "the lead agent"}</span>
        <textarea name="first-task" rows={5} maxLength={65536} value={task} onChange={(e) => setTask(e.target.value)} placeholder="Leave empty to set up the team only. You confirm before it is sent." />
      </label>

      <h2 className="h2">4. Launch</h2>
      {hints.length > 0 && (
        <div className="note note--warn small">The service will likely reject this:
          <ul>{hints.map((h, i) => <li key={i}><strong>{h.where}:</strong> {h.message}</li>)}</ul>
        </div>
      )}
      {blockers.length > 0 && <ul className="note note--bad small" aria-label="Before you launch">{blockers.map((b) => <li key={b}>{b}</li>)}</ul>}
      {networked.length > 0 && <div className="note note--bad small">Outbound network access to any host is on for: {networked.map((a) => a.name).join(", ")}.</div>}
      <div className="row">
        <button type="button" className="btn btn--primary" disabled={blockers.length > 0} onClick={onStart}>Register and preview</button>
        <span className="muted small">You review every file before it is written.</span>
      </div>
    </>
  );
}

const RUNNABLE: AgentConfig["harness"][] = ["claude", "codex", "opencode", "relay"];

function AgentCard({ a, free, caps, onChange }: { a: AgentConfig; free: string[]; caps: Capabilities | undefined; onChange: (a: AgentConfig) => void }) {
  const [owns, setOwns] = useState(() => a.owns.map((o) => o.path).join("\n"));
  const editOwns = (text: string) => {
    setOwns(text);
    const refs = textToPathRefs(text, a.cwd_folder_id);
    onChange({ ...a, owns: refs.filter((r, i) => refs.findIndex((x) => x.folder_id === r.folder_id && x.path === r.path) === i) });
  };
  const adapter = caps?.adapters.find((x) => x.harness === a.harness);
  const profiles = caps?.permission_profiles.filter((x) => x.harness === a.harness) ?? [];
  const profile = profiles.find((x) => x.id === a.permission_profile);
  const globs = a.owns.filter((o) => hasGlob(o.path));
  return (
    <fieldset className="card" aria-label={`Agent ${a.id}`}>
      <div className="grid2">
        <label className="field"><span>Name</span><input name={`${a.id}-name`} value={a.name} maxLength={80} onChange={(e) => onChange({ ...a, name: e.target.value })} /></label>
        <label className="field"><span>Harness</span>
          <select name={`${a.id}-harness`} value={a.harness} onChange={(e) => onChange(withHarness(a, e.target.value as AgentConfig["harness"]))}>
            {RUNNABLE.map((h) => <option key={h} value={h}>{h}{h === "relay" ? " (you paste briefs)" : ""}</option>)}
          </select>
        </label>
      </div>
      <label className="field"><span>Model</span><input name={`${a.id}-model`} value={a.model} onChange={(e) => onChange({ ...a, model: e.target.value })} placeholder={a.harness === "opencode" ? "provider/model" : ""} /></label>
      {adapter && adapter.availability !== "available" && adapter.availability !== "manual" && <div className="note note--warn small">{a.harness} is {adapter.availability}: {adapter.reason}</div>}
      <label className="field"><span>Owns (one path per line)</span><textarea name={`${a.id}-owns`} rows={4} value={owns} onChange={(e) => editOwns(e.target.value)} placeholder="src" /></label>
      {a.owns.length === 0 && <div className="muted small">No owned paths: {a.name || "this agent"} can read the project but not edit it.</div>}
      {globs.length > 0 && <div className="note note--warn small">Glob characters in {globs.map((o) => o.path).join(", ")} may widen the harness's edit rules.</div>}
      {free.length > 0 && (
        <div className="badges" role="group" aria-label={`Unassigned entries for ${a.name}`}>
          {free.map((e) => <button key={e} type="button" className="badge badge--add" onClick={() => editOwns([owns.trimEnd(), e].filter(Boolean).join("\n"))}>+ {e}</button>)}
        </div>
      )}
      {a.harness === "codex" ? <CodexNetworkGuard a={a} onChange={onChange} /> : a.harness !== "relay" && (
        <label className="field"><span>Permission profile</span>
          <select name={`${a.id}-permission-profile`} value={a.permission_profile} onChange={(e) => onChange({ ...a, permission_profile: e.target.value })}>
            <option value="member">member: edits owned paths, uses the log and mas call</option>
            <option value="default">default: restricted, may be unable to edit or reply</option>
          </select>
        </label>
      )}
      <details className="muted small">
        <summary>Workflow guard, not an OS sandbox</summary>
        {profile && <p>{profile.description}</p>}
        {adapter && adapter.guard_coverage.limitations.length > 0 && <ul>{adapter.guard_coverage.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>}
        {!adapter && <p>Limits for {a.harness} could not be read from the service.</p>}
      </details>
    </fieldset>
  );
}

// ---- stage 4: launch -------------------------------------------------------------------------

type StepState = "waiting" | "working" | "attention" | "done";
const STEP_TONE = { waiting: "off", working: "warn", attention: "bad", done: "ok" } as const;

function Step({ n, title, state, children }: { n: number; title: string; state: StepState; children?: ReactNode }) {
  return (
    <li className="step" aria-label={`Step ${n}: ${title}`}>
      <div className="row"><strong>{n}. {title}</strong><Pill tone={STEP_TONE[state]}>{state}</Pill></div>
      {children && <div className="form">{children}</div>}
    </li>
  );
}

/** Steps 2-4. Each key stays the same until the service has given a verdict on that request. */
function RegisteredSteps({ projectId, launch, update, onRestart }: { projectId: string; launch: Launch; update: (p: Partial<Launch>) => void; onRestart: () => void }) {
  const previewReq = usePreviewProject(projectId);
  const applyReq = useApplyProject(projectId);
  const message = useAgentAction(projectId).message;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [failure, setFailure] = useState<{ step: 2 | 3 | 4; error: unknown } | null>(null);
  const errorOf = (step: 2 | 3 | 4) => (failure?.step === step ? failure.error : null);

  const runPreview = async (adopt: boolean) => {
    const key = adopt === launch.adopt ? launch.previewKey : idempotencyKey(); // another body needs another key
    setFailure(null);
    setPreview(null);
    setPreviewing(true);
    update({ adopt, previewKey: key });
    try {
      let etag = launch.etag;
      if (!etag) {
        const r = await get<ProjectRecord>(`/projects/${encodeURIComponent(projectId)}`);
        etag = r.etag ?? `"${r.data.revision}"`;
        update({ etag });
      }
      setPreview(await previewReq.mutateAsync({ etag, key, adoptRoster: adopt }));
      update({ previewKey: idempotencyKey() });
    } catch (error) {
      if (outcome(error) !== "unanswered") update({ previewKey: idempotencyKey() });
      if (error instanceof ApiError && error.code === "revision_conflict") update({ etag: undefined });
      setFailure({ step: 2, error });
    } finally { setPreviewing(false); }
  };

  // Previewing writes nothing, so it follows registration directly. A submitted apply is reconciled instead.
  const started = useRef(false);
  useEffect(() => {
    if (started.current || launch.applied || launch.applyId) return;
    started.current = true;
    void runPreview(launch.adopt);
  }, []);

  const runApply = async () => {
    const id = launch.applyId ?? preview?.preview_id;
    if (!id || !launch.etag) return;
    setFailure(null);
    update({ applyId: id });
    try {
      await applyReq.mutateAsync({ previewId: id, etag: launch.etag, key: launch.applyKey });
      update({ applied: true, applyId: undefined });
    } catch (error) {
      if (outcome(error) !== "unanswered") update({ applyKey: idempotencyKey() });
      if (needsNewPreview(error)) { update({ applyId: undefined }); setPreview(null); }
      if (error instanceof ApiError && error.code === "revision_conflict") update({ etag: undefined });
      setFailure({ step: 3, error });
    }
  };

  const lead = leadAgent(launch.config);
  const send = async () => {
    if (!lead || launch.uncertain || launch.delivery) return;
    setFailure(null);
    update({ sending: true });
    try {
      const delivery = await message.mutateAsync({ agent: lead.id, body: { text: launch.task, log_id: lead.log_ids[0] }, key: launch.messageKey });
      update({ delivery, sending: false });
    } catch (error) {
      const o = outcome(error);
      if (o === "uncertain") update({ uncertain: true, sending: false });
      if (o === "rejected") update({ sending: false, messageKey: idempotencyKey() });
      setFailure({ step: 4, error });
    }
  };

  const applying = applyReq.isPending;
  const reconcile = !!launch.applyId && !applying;
  const d = launch.delivery;
  const busy = previewing || applying || message.isPending;
  return (
    <>
      <Step n={2} title="Preview files" state={launch.applied || launch.applyId ? "done" : previewing ? "working" : errorOf(2) || (preview && !preview.can_apply) ? "attention" : preview ? "done" : "waiting"}>
        {!launch.applied && (
          <>
            <ErrorNote error={errorOf(2)} />
            {preview && (
              <PreviewView pv={preview} adopted={launch.adopt} busy={busy || reconcile} onAdopt={() => void runPreview(true)}>
                {!preview.can_apply && <span className="muted small">Resolve the conflicts, then preview again.</span>}
              </PreviewView>
            )}
            {!launch.applyId && <div className="row"><button type="button" className="btn" disabled={busy} onClick={() => void runPreview(launch.adopt)}>{previewing ? "Previewing..." : "Preview again"}</button></div>}
          </>
        )}
      </Step>

      <Step n={3} title="Apply" state={launch.applied ? "done" : applying ? "working" : reconcile || errorOf(3) ? "attention" : "waiting"}>
        {launch.applied ? <span className="muted small">Files written. No agent has been started.</span> : (
          <>
            <ErrorNote error={errorOf(3)} />
            {reconcile ? (
              <>
                <div className="note note--warn small">The apply was submitted but not confirmed; some files may already be written. Reconciling finishes the same preview (<code>{launch.applyId}</code>) without writing anything twice.</div>
                <div className="row"><button type="button" className="btn btn--primary" onClick={() => void runApply()}>Retry / Reconcile Apply</button></div>
              </>
            ) : (
              <div className="row"><button type="button" className="btn btn--primary" disabled={!preview?.can_apply || !launch.etag || busy} onClick={() => void runApply()}>Apply these files</button></div>
            )}
          </>
        )}
      </Step>

      <Step n={4} title="First task" state={d ? "done" : launch.uncertain ? "attention" : message.isPending ? "working" : errorOf(4) || launch.sending ? "attention" : "waiting"}>
        {d ? (
          <div className="note note--ok">
            <div className="row">Written to the log for {lead?.name}. Delivery receipt: <DeliveryState d={d} /></div>
            {d.reason && <div className="muted small">{d.reason}</div>}
            {d.thread_ref && <Link to={`/threads/${d.thread_ref.project_id}/${d.thread_ref.log_id}/${d.thread_ref.thread_id}`}>Open {d.thread_ref.thread_id}</Link>}
          </div>
        ) : launch.uncertain ? (
          <>
            <ErrorNote error={errorOf(4)} />
            <div className="note note--bad">
              The service cannot tell whether your message was written, so it will not be sent again. Look in{" "}
              <Link to={`/threads/${projectId}`}>the project's threads</Link> first. If the thread is there, use Call on{" "}
              <Link to={`/agents/${projectId}`}>the agents page</Link> to point {lead?.name} at it.
            </div>
          </>
        ) : lead ? (
          <>
            <label className="field"><span>Message to {lead.name}</span>
              <textarea name="first-task" rows={4} maxLength={65536} value={launch.task} disabled={launch.sending} onChange={(e) => update({ task: e.target.value })} />
            </label>
            <ErrorNote error={errorOf(4)} />
            {launch.sending && !message.isPending && <div className="note note--warn small">No answer arrived for this message. Checking repeats the identical request, which the service answers without writing it twice.</div>}
            <div className="row">
              <button type="button" className="btn btn--primary" disabled={!launch.applied || message.isPending || !launch.task.trim()} onClick={() => void send()}>
                {launch.sending && !message.isPending ? "Check delivery" : `Send to ${lead.name}`}
              </button>
              <span className="muted small">{lead.harness === "relay" ? "You relay this message by hand." : `Starts a ${lead.harness} turn, which uses your quota.`}</span>
            </div>
          </>
        ) : <span className="muted small">No member belongs to a log, so there is nobody to message.</span>}
      </Step>
      <li className="row">
        <Link className="btn" to={`/agents/${projectId}`}>Open agents</Link>
        <Link className="btn" to={`/projects/${projectId}`}>Open project</Link>
        <button type="button" className="btn" disabled={busy} onClick={onRestart}>Start another Quick Task</button>
        {!launch.applied && <span className="muted small">The registered draft stays under Projects.</span>}
      </li>
    </>
  );
}
