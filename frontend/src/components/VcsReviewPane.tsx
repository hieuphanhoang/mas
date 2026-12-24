// Read-only Git review of one registered folder, next to an Owner answer. It never writes: the only thing
// that leaves it is the service's review_snapshot, handed to the answer form unchanged.
import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { useFileContent, useVcsCommits, useVcsDiff, useVcsStatus } from "../api/queries";
import type { AgentView, DiffTarget, FileRev, ProjectConfig, ReviewSnapshot, VcsDiff, VcsFile } from "../api/types";
import { shortSha, visible } from "../lib/diff";
import { DiffView, FileText, ROW_LIMIT, type DiffMode } from "./DiffView";
import { Button, Empty, ErrorNote, Loading, Pill, Sep, fmtTime } from "./ui";

type Tab = "unstaged" | "staged" | "head" | "commits";
const TABS: { id: Tab; label: string; title: string }[] = [
  { id: "unstaged", label: "Unstaged", title: "Working files compared with the index, including untracked files" },
  { id: "staged", label: "Staged", title: "The index compared with HEAD" },
  { id: "head", label: "HEAD", title: "Working files compared with HEAD: staged, unstaged and untracked together" },
  { id: "commits", label: "Commits", title: "Recent commits of this folder" },
];

/** Diff rows opened by themselves; files beyond this start collapsed so a large review stays responsive. */
const AUTO_ROWS = 3000;

export const approvalLine = (s: ReviewSnapshot) =>
  `Approved ${s.head_sha ? `at HEAD ${shortSha(s.head_sha)}` : "before the first commit"} (snapshot ${s.digest?.slice(0, 12)})`;

/** Declared assignment only: it says who the path belongs to, never who wrote the change. */
export function assignment(ids: string[], agents: AgentView[]) {
  return ids.length ? `Assigned to ${ids.map((id) => agents.find((a) => a.config.id === id)?.config.name ?? id).join(", ")}` : "Outside declared owns";
}

/** Why this diff cannot back an approval, or null when its snapshot can be attached. */
export function snapshotBlock(diff: Pick<VcsDiff, "files" | "truncated"> & { review_snapshot?: ReviewSnapshot }): string | null {
  if (diff.review_snapshot?.digest) return null;
  if (!diff.files.length && !diff.truncated) return "There are no changed files in this view, so there is nothing to approve as a version.";
  if (diff.truncated) return "This diff is truncated, so it cannot be approved as a version. Use \"Review only this file\" to review a smaller part completely.";
  return "The service gave no snapshot for this diff, so it cannot be approved as a version.";
}

export interface ReviewPaneProps {
  projectId: string;
  folders: ProjectConfig["folders"];
  folderId: string;
  onFolder: (id: string) => void;
  agents: AgentView[];
  asker: AgentView | undefined;
  /** A path to open, from a clicked file chip. The pane calls onJumped once it is on screen. */
  jump: string | null;
  onJumped: () => void;
  attached: ReviewSnapshot | null;
  onAttach: (s: ReviewSnapshot, insertApproval: boolean) => void;
  /** The service reported drift: what is on screen is outdated until onRefresh. */
  drifted: boolean;
  onRefresh: () => void;
}

export function VcsReviewPane(props: ReviewPaneProps) {
  const { folders, folderId, onFolder } = props;
  return (
    <section className="review" aria-label="File review">
      <div className="row row--between">
        <h2 className="review__title">Review files</h2>
        <div className="row">
          <label className="field field--inline">
            <span>Folder</span>
            <select name="review-folder" value={folderId} onChange={(e) => onFolder(e.target.value)}>
              {folders.map((f) => <option key={f.id} value={f.id} title={f.path}>{f.id}</option>)}
            </select>
          </label>
          <Button type="button" onClick={props.onRefresh}>Refresh</Button>
        </div>
      </div>
      {/* key: tab, commit and open files belong to one folder */}
      <FolderReview key={folderId} {...props} />
    </section>
  );
}

function FolderReview({ projectId, folderId, agents, asker, jump, onJumped, attached, onAttach, drifted }: ReviewPaneProps) {
  const [tab, setTab] = useState<Tab>("head");
  const [commit, setCommit] = useState<string>();
  const [only, setOnly] = useState<string>();
  const [mode, setMode] = useState<DiffMode>("unified");
  const [askerOnly, setAskerOnly] = useState(false);
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const [reading, setReading] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ path: string } | null>(null);
  const sections = useRef(new Map<string, HTMLElement>());

  const target: DiffTarget = tab === "commits" ? "commit" : tab;
  const status = useVcsStatus(projectId, folderId);
  const diff = useVcsDiff(projectId, folderId, target, { commit: tab === "commits" ? commit : undefined, path: only });
  // Outside a Git worktree the status has neither a HEAD nor a branch (contract 0.6.0); a repository that
  // cannot be read is an error. A branch without commits has a name but no HEAD.
  const noGit = status.error instanceof ApiError ? status.error.code === "git_error"
    : !!status.data && !status.data.head_sha && !status.data.branch;
  // After a failed refresh the last diff is still in memory; never present it as current.
  const data = diff.error ? undefined : diff.data;

  const go = (t: Tab) => { setTab(t); setCommit(undefined); setOnly(undefined); };

  // Bring a clicked path on screen: in this diff, else in the HEAD diff, else as a plain file.
  useEffect(() => {
    if (!jump || diff.isFetching || status.isFetching) return;
    const same = (f: VcsFile) => f.path === jump || f.old_path === jump;
    const hit = data?.files.find(same);
    if (hit) {
      setToggled((t) => ({ ...t, [hit.path]: true }));
      if (askerOnly && asker && !hit.owner_agent_ids.includes(asker.config.id)) setAskerOnly(false);
      setFocus({ path: hit.path });
    } else if (only) {
      setOnly(undefined);
      return;
    } else if (tab !== "head" && status.data?.files.some(same)) {
      go("head");
      return;
    } else {
      setReading(jump);
      setFocus({ path: "" });
    }
    onJumped();
  }, [jump, onJumped, data, diff.isFetching, status.isFetching, status.data, only, tab, askerOnly, asker]);

  useEffect(() => {
    if (!focus) return;
    const el = sections.current.get(focus.path);
    el?.scrollIntoView?.({ block: "start" });
    el?.focus({ preventScroll: true });
  }, [focus]);

  const register = (path: string) => (el: HTMLElement | null) => {
    if (el) sections.current.set(path, el);
    else sections.current.delete(path);
  };

  const files = data?.files ?? [];
  const shown = askerOnly && asker ? files.filter((f) => f.owner_agent_ids.includes(asker.config.id)) : files;
  let rows = 0;
  const auto = new Set<string>();
  for (const f of shown) {
    rows += Math.min(ROW_LIMIT, f.patch?.split("\n").length ?? 0);
    if (rows <= AUTO_ROWS || !auto.size) auto.add(f.path);
  }
  const isOpen = (f: VcsFile) => toggled[f.path] ?? auto.has(f.path);

  const reader = reading && (
    <section className="review__file" ref={register("")} tabIndex={-1} aria-label={`File ${reading}`}>
      <div className="review__filehead">
        <code>{visible(reading)}</code>
        <Button type="button" onClick={() => setReading(null)}>Close file</Button>
      </div>
      <FileReader key={reading} projectId={projectId} folderId={folderId} path={reading} agents={agents} />
    </section>
  );

  if (noGit) {
    return (
      <>
        <div className="note note--warn">This folder is not a readable Git repository, so there is no diff to review or approve. Files can still be opened from <code>folder:path</code> references in the thread.</div>
        {reader}
      </>
    );
  }

  return (
    <>
      <StatusLine q={status} />
      <div className="tabs" role="group" aria-label="Compare">
        {TABS.map((t) => <button key={t.id} type="button" title={t.title} className={`tab ${tab === t.id ? "tab--on" : ""}`} aria-pressed={tab === t.id} onClick={() => go(t.id)}>{t.label}</button>)}
      </div>
      {reader}
      {tab === "commits" && <Commits projectId={projectId} folderId={folderId} selected={commit} onSelect={(c) => { setCommit(c); setOnly(undefined); }} />}
      <ErrorNote error={diff.error} />
      {diff.isLoading && <Loading />}
      {data && (
        <>
          <div className="row row--between">
            <div className="row" role="group" aria-label="Files to show">
              <Toggle on={!askerOnly} onClick={() => setAskerOnly(false)}>All changed files</Toggle>
              <Toggle on={askerOnly} disabled={!asker} title={asker ? `Paths in the declared owns of ${asker.config.name}` : "The asker is not an agent of this project"} onClick={() => setAskerOnly(true)}>Asker&apos;s assigned paths</Toggle>
            </div>
            <div className="row" role="group" aria-label="Diff layout">
              <Toggle on={mode === "unified"} onClick={() => setMode("unified")}>Unified</Toggle>
              <Toggle on={mode === "split"} onClick={() => setMode("split")}>Split</Toggle>
            </div>
          </div>
          {only && <div className="note small">Showing only <code>{visible(only)}</code>. <button type="button" className="linklike" onClick={() => setOnly(undefined)}>Show every file</button></div>}
          {data.truncated && <div className="note note--warn small">This diff is <strong>truncated</strong>: some files or lines are missing.</div>}
          {!shown.length && <Empty>{files.length ? "None of the changed files are in the asker's assigned paths." : "No changes in this view."}</Empty>}
          {shown.length > 0 && (
            <ul className="review__list" aria-label="Changed files">
              {shown.map((f) => (
                <li key={f.path}>
                  <button type="button" className="linklike" onClick={() => { setToggled((t) => ({ ...t, [f.path]: true })); setFocus({ path: f.path }); }}>
                    <code>{f.old_path && <>{visible(f.old_path)} -&gt; </>}{visible(f.path)}</code>
                  </button>
                  <FileBadges f={f} />
                  <span className={`badge ${f.owner_agent_ids.length ? "" : "badge--warn"}`} title="From the declared owns in the project setup. It does not show who made the change.">{assignment(f.owner_agent_ids, agents)}</span>
                </li>
              ))}
            </ul>
          )}
          {shown.map((f) => (
            <section key={f.path} className="review__file" ref={register(f.path)} tabIndex={-1} aria-label={`Changes in ${f.path}`}>
              <FileChanges f={f} target={target} mode={mode} open={isOpen(f)} onToggle={() => setToggled((t) => ({ ...t, [f.path]: !isOpen(f) }))}
                projectId={projectId} folderId={folderId} agents={agents} onOnly={only || files.length < 2 ? undefined : () => setOnly(f.path)} />
            </section>
          ))}
          <Approve diff={data} busy={diff.isFetching} drifted={drifted} hidden={files.length - shown.length} collapsed={shown.filter((f) => !isOpen(f)).length} attached={attached} onAttach={onAttach} />
        </>
      )}
    </>
  );
}

function Toggle({ on, ...rest }: { on: boolean } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" aria-pressed={on} className={`btn btn--toggle ${on ? "btn--on" : ""}`} {...rest} />;
}

function StatusLine({ q }: { q: ReturnType<typeof useVcsStatus> }) {
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorNote error={q.error} />;
  const { files, head_sha, branch, truncated } = q.data;
  const n = (f: (x: VcsFile) => boolean) => files.filter(f).length;
  const untracked = n((f) => f.status === "untracked");
  const parts = [
    `${files.length}${truncated ? "+" : ""} changed`,
    n((f) => f.staged) && `${n((f) => f.staged)} staged`,
    n((f) => f.unstaged && f.status !== "untracked") && `${n((f) => f.unstaged && f.status !== "untracked")} unstaged`,
    untracked && `${untracked} untracked`,
    n((f) => f.status === "conflicted") && `${n((f) => f.status === "conflicted")} conflicted`,
  ].filter(Boolean);
  return (
    <div className="muted small">
      {head_sha ? <>HEAD <code title={head_sha}>{shortSha(head_sha)}</code></> : "No commits yet"}
      {branch ? <> on <code>{visible(branch)}</code></> : " (detached HEAD)"}<Sep />working tree {files.length || truncated ? parts.join(", ") : "clean"}
    </div>
  );
}

function FileBadges({ f }: { f: VcsFile }) {
  return (
    <>
      <Pill tone={f.status === "conflicted" ? "bad" : f.status === "added" || f.status === "untracked" ? "ok" : f.status === "modified" ? "info" : "warn"}>{f.status.replace("_", " ")}</Pill>
      {f.is_binary && <Pill tone="warn">binary</Pill>}
      {f.is_lfs && <Pill tone="warn">lfs</Pill>}
      {f.truncated && <Pill tone="bad">truncated</Pill>}
    </>
  );
}

function Commits({ projectId, folderId, selected, onSelect }: { projectId: string; folderId: string; selected: string | undefined; onSelect: (sha: string | undefined) => void }) {
  const q = useVcsCommits(projectId, folderId);
  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <ErrorNote error={q.error} />;
  const current = q.data.items.find((c) => c.sha === selected);
  if (selected) {
    return (
      <div className="row">
        <Button type="button" onClick={() => onSelect(undefined)}>All commits</Button>
        <span><code title={selected}>{shortSha(selected)}</code> {current && visible(current.subject)}</span>
      </div>
    );
  }
  if (!q.data.items.length) return <Empty>No commits in this folder yet.</Empty>;
  return (
    <ul className="list" aria-label="Recent commits">
      {q.data.items.map((c) => (
        <li key={c.sha} className="list__item">
          <button type="button" className="linklike" onClick={() => onSelect(c.sha)}>
            <div><code>{shortSha(c.sha)}</code> {visible(c.subject)}</div>
            <div className="muted small">{visible(c.author)}<Sep />{fmtTime(c.timestamp)}</div>
          </button>
        </li>
      ))}
    </ul>
  );
}

function FileChanges({ f, target, mode, open, onToggle, onOnly, projectId, folderId, agents }: {
  f: VcsFile; target: DiffTarget; mode: DiffMode; open: boolean; onToggle: () => void; onOnly?: () => void; projectId: string; folderId: string; agents: AgentView[];
}) {
  const [full, setFull] = useState(false);
  return (
    <>
      <div className="review__filehead">
        <button type="button" className="linklike" aria-expanded={open} onClick={onToggle}>{open ? "\u25be" : "\u25b8"} <code>{visible(f.path)}</code></button>
        <div className="row">
          {onOnly && <Button type="button" variant="ghost" onClick={onOnly}>Review only this file</Button>}
          <Button type="button" aria-pressed={full} onClick={() => { setFull(!full); if (!open) onToggle(); }}>{full ? "Show changes" : "Read full file"}</Button>
        </div>
      </div>
      {open && full && (
        <>
          {target === "commit" && <div className="muted small">This is the file as it is now, not as it was in the commit.</div>}
          <FileReader projectId={projectId} folderId={folderId} path={f.path} headPath={target === "commit" ? undefined : f.old_path ?? undefined} initial={f.status === "deleted" ? "HEAD" : "worktree"} agents={agents} />
        </>
      )}
      {open && !full && (
        <>
          {f.is_lfs && <div className="muted small">Git LFS file: only the pointer text is compared, not the stored content.</div>}
          {f.patch !== null
            ? <DiffView patch={f.patch} mode={mode} label={f.path} />
            : <div className="note small">{f.is_binary ? "Binary file: there is no text diff." : "The diff of this file was left out because the review is too large."}</div>}
          {f.truncated && f.patch !== null && <div className="note note--warn small">The diff of this file is truncated here.</div>}
        </>
      )}
    </>
  );
}

function FileReader({ projectId, folderId, path, headPath, initial = "worktree", agents }: { projectId: string; folderId: string; path: string; headPath?: string; initial?: FileRev; agents: AgentView[] }) {
  const [rev, setRev] = useState<FileRev>(initial);
  const q = useFileContent(projectId, folderId, rev === "HEAD" ? headPath ?? path : path, rev);
  return (
    <div className="review__reader">
      <div className="row" role="group" aria-label="File version">
        <Toggle on={rev === "worktree"} onClick={() => setRev("worktree")}>Working tree</Toggle>
        <Toggle on={rev === "HEAD"} onClick={() => setRev("HEAD")}>At HEAD</Toggle>
        {q.data && <span className="muted small">{assignment(q.data.owner_agent_ids, agents)}</span>}
      </div>
      {q.isLoading && <Loading />}
      {q.error instanceof ApiError && q.error.status === 404
        ? <div className="note small">The file does not exist {rev === "HEAD" ? "at HEAD" : "in the working tree"}.</div>
        : <ErrorNote error={q.error} />}
      {q.data && !q.error && (
        <>
          {q.data.is_lfs && <div className="note note--warn small">Git LFS pointer: the stored content is not shown.</div>}
          {q.data.truncated && <div className="note note--warn small">Only the first 512 KiB of this file is shown (truncated).</div>}
          {q.data.is_binary || q.data.content === null
            ? <div className="note small">Binary file: it cannot be shown as text.</div>
            : <FileText text={q.data.content} label={`${path}, ${rev}`} />}
        </>
      )}
    </div>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function Approve({ diff, busy, drifted, hidden, collapsed, attached, onAttach }: {
  diff: VcsDiff; busy: boolean; drifted: boolean; hidden: number; collapsed: number; attached: ReviewSnapshot | null; onAttach: ReviewPaneProps["onAttach"];
}) {
  const s = diff.review_snapshot;
  const block = drifted ? "The files changed since this diff was read. Refresh the diff first." : busy ? "Refreshing the diff." : snapshotBlock(diff);
  const same = !!attached && !!s?.digest && attached.digest === s.digest;
  const unseen = [
    hidden && `${plural(hidden, "file")} hidden by the filter`,
    collapsed && `${collapsed} collapsed`,
    diff.files.some((f) => f.is_binary) && `${diff.files.filter((f) => f.is_binary).length} binary`,
  ].filter(Boolean);
  return (
    <div className="review__approve" role="group" aria-label="Version-bound approval">
      {block ? <div id="snapshot-block" className="small">{block}</div> : (
        <div className="small">
          Snapshot <code>{s.digest!.slice(0, 12)}</code> covers {plural(s.files.length, "path")}{s.head_sha && <> at HEAD <code>{shortSha(s.head_sha)}</code></>}
          {unseen.length > 0 && <strong> including {unseen.join(", ")}</strong>}.
          {diff.target === "commit" && " It guards these files as they are now, not the commit you are viewing."}
        </div>
      )}
      <div className="row">
        <Button type="button" disabled={!!block || same} aria-describedby={block ? "snapshot-block" : undefined} onClick={() => onAttach(s, false)}>Attach reviewed snapshot</Button>
        <Button type="button" disabled={!!block} aria-describedby={block ? "snapshot-block" : undefined} onClick={() => onAttach(s, true)}>Insert reviewed approval</Button>
        {same && <Pill tone="ok">attached</Pill>}
        {attached && !same && !drifted && <span className="small">Your answer is bound to a different snapshot than this view.</span>}
      </div>
    </div>
  );
}
