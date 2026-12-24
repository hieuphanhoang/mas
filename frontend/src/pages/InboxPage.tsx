import { useCallback, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ApiError, idempotencyKey } from "../api/client";
import { keys, useAgents, useInbox, useProject, useReplyAsOwner, useThread, useVcsStatus } from "../api/queries";
import { threadKey, type ReviewSnapshot, type ThreadRef, type ThreadSummary } from "../api/types";
import { shortSha } from "../lib/diff";
import { Markdown, splitFolderPath } from "../lib/markdown";
import { wakeBlock, wakeTargets } from "../lib/wake";
import { VcsReviewPane, approvalLine } from "../components/VcsReviewPane";
import { Button, Empty, ErrorNote, FreshnessNote, Loading, Sep, StatusPill, fmtTime, Pill } from "../components/ui";

export function InboxPage() {
  const q = useInbox();
  const [selected, setSelected] = useState<ThreadRef | null>(null);
  const [listOpen, setListOpen] = useState(true);
  return (
    <section className={`split ${listOpen ? "split--inbox" : "split--solo"}`}>
      {listOpen && <aside className="split__side">
        <h1 className="h1">Awaiting you</h1>
        <ErrorNote error={q.error} />
        {q.isLoading && <Loading />}
        {q.data && q.data.items.length === 0 && <Empty>Nothing is waiting on you.</Empty>}
        {q.data && (
          <ul className="list">
            {q.data.items.map((t) => (
              <li key={`${t.thread_ref.project_id}/${t.thread_ref.log_id}/${t.thread_ref.thread_id}`} className={`list__item ${selected && sameRef(selected, t.thread_ref) ? "list__item--on" : ""}`}>
                <button className="linklike" onClick={() => setSelected(t.thread_ref)}>
                  <div className="row row--between"><code>{t.thread_ref.project_id}/{t.thread_ref.log_id}/{t.thread_ref.thread_id}</code><StatusPill status={t.status} /></div>
                  <div>{t.title}</div>
                  <div className="muted small">from {t.from_name}<Sep />since {fmtTime(t.updated_at)}</div>
                </button>
              </li>
            ))}
          </ul>
        )}
        {q.data && q.data.sources.some((s) => s.freshness.state !== "current") && (
          <div className="note note--warn small">
            Some logs could not be read; an empty list does not mean nothing is waiting:
            <ul>{q.data.sources.filter((s) => s.freshness.state !== "current").map((s) => <li key={`${s.project_id}/${s.log_id}`}><code>{s.project_id}/{s.log_id}</code> <FreshnessNote f={s.freshness} /></li>)}</ul>
          </div>
        )}
      </aside>}
      <div className="split__main inbox">
        <div><Button aria-expanded={listOpen} onClick={() => setListOpen(!listOpen)}>{listOpen ? "Hide inbox list" : "Show inbox list"}</Button></div>
        {/* key = full thread identity: a draft, snapshot or wake choice must never carry over to another ASK (AGENT-005 #1) */}
        {selected ? <AnswerPane key={threadKey(selected)} r={selected} summary={q.data?.items.find((t) => sameRef(t.thread_ref, selected))} /> : <Empty>Select a question to answer it. Your words are written verbatim into the thread as the Owner.</Empty>}
      </div>
    </section>
  );
}

const sameRef = (a: ThreadRef, b: ThreadRef) => a.project_id === b.project_id && a.log_id === b.log_id && a.thread_id === b.thread_id;

function AnswerPane({ r, summary }: { r: ThreadRef; summary?: ThreadSummary }) {
  const qc = useQueryClient();
  const thread = useThread(r);
  const agents = useAgents(r.project_id);
  const project = useProject(r.project_id);
  const reply = useReplyAsOwner();
  const [body, setBody] = useState("");
  const [wake, setWake] = useState<string>("");
  const [key, setKey] = useState(() => idempotencyKey());
  const [reviewOpen, setReviewOpen] = useState(true);
  const [chosenFolder, setChosenFolder] = useState<string>();
  const [jump, setJump] = useState<string | null>(null);
  const [attached, setAttached] = useState<ReviewSnapshot | null>(null);
  /** The approval line this form wrote into the answer; it must leave together with its snapshot. */
  const [inserted, setInserted] = useState<string | null>(null);
  /** changed: the service refused the snapshot. refreshed: the new diff still has to be reviewed. */
  const [drift, setDrift] = useState<"changed" | "refreshed" | null>(null);

  const asker = summary?.from_name ?? thread.data?.metadata.from_name;
  const askerAgent = agents.data?.items.find((a) => a.config.name === asker);
  const targets = wakeTargets(agents.data?.items ?? [], r.log_id).map((a) => ({ a, block: wakeBlock(a, project.data) }));
  const wakeTarget = targets.find((t) => t.a.config.id === wake);

  const config = project.data?.config;
  const folders = config?.folders ?? [];
  const settled = !agents.isLoading && (!!asker || !thread.isLoading);
  const folderId = folders.length && settled
    ? (folders.find((f) => f.id === chosenFolder) ?? folders.find((f) => f.id === askerAgent?.config.cwd_folder_id) ?? folders.find((f) => f.path === config?.project.root) ?? folders[0]).id
    : undefined;
  const status = useVcsStatus(r.project_id, folderId);
  const clickablePaths = useMemo(() => new Set(status.data?.files.map((f) => f.path)), [status.data]);
  const folderIds = useMemo(() => new Set(config?.folders.map((f) => f.id)), [config]);

  const openPath = (text: string) => {
    const ref = clickablePaths.has(text) ? null : splitFolderPath(text, folderIds);
    if (ref) setChosenFolder(ref.folderId);
    setJump(ref ? ref.path : text);
    setReviewOpen(true);
  };
  const onJumped = useCallback(() => setJump(null), []);

  const without = (text: string, line: string | null) => (line ? text.split("\n").filter((l) => l !== line).join("\n").trimEnd() : text);
  const attach = (s: ReviewSnapshot, insertApproval: boolean) => {
    const line = insertApproval ? approvalLine(s) : null;
    const rest = without(body, inserted);
    setAttached(s);
    setInserted(line);
    setBody(line ? `${rest}${rest.trim() ? "\n\n" : ""}${line}` : rest);
    setDrift(null);
  };
  const detach = () => {
    setAttached(null);
    setBody(without(body, inserted));
    setInserted(null);
  };

  const refresh = () => {
    let folder = folderId;
    if (drift === "changed") {
      // The approval was for the old files: drop it, show the new diff and ask for a new decision.
      folder = attached?.folder_id ?? folderId;
      detach();
      setKey(idempotencyKey());
      reply.reset();
      setDrift("refreshed");
      setChosenFolder(folder);
      setReviewOpen(true);
    }
    if (folder) void qc.invalidateQueries({ queryKey: keys.vcs(r.project_id, folder) });
  };

  const send = (e: React.FormEvent) => {
    e.preventDefault();
    if (!thread.data || drift || wakeTarget?.block) return;
    reply.mutate(
      {
        ref: r, key,
        body: {
          body, expected_revision: thread.data.metadata.revision,
          ...(wakeTarget ? { wake_agent_id: wake } : {}),
          ...(attached ? { review_snapshot: attached } : {}),
        },
      },
      {
        onSuccess: () => { setBody(""); setWake(""); setAttached(null); setInserted(null); setKey(idempotencyKey()); },
        onError: (error) => {
          if (!(error instanceof ApiError)) return; // no answer from the service: the same key makes a retry safe
          if (error.code === "snapshot_changed") { setDrift("changed"); return; }
          // The service replays a refusal for the same key, so a corrected answer needs a new one. A second
          // write is still impossible: expected_revision no longer matches once an answer is in the thread.
          if (error.status < 500) setKey(idempotencyKey());
          if (error.status === 409) { void thread.refetch(); void agents.refetch(); }
        },
      },
    );
  };

  return (
    <div className={`inbox__cols ${reviewOpen ? "inbox__cols--review" : ""}`}>
      <article className="inbox__col">
        <div className="row row--between">
          <h1 className="h1"><code>{r.thread_id}</code> {thread.data?.metadata.title}</h1>
          <div className="row">
            <Button aria-expanded={reviewOpen} onClick={() => setReviewOpen(!reviewOpen)}>{reviewOpen ? "Hide file review" : "Show file review"}</Button>
            <Link className="btn" to={`/threads/${r.project_id}/${r.log_id}/${r.thread_id}`}>Open in Threads</Link>
          </div>
        </div>
        {thread.isLoading && <Loading />}
        <ErrorNote error={thread.error} />
        {thread.data && <div className="scroll"><Markdown source={thread.data.markdown} onCodePathClick={openPath} clickablePaths={clickablePaths} folderIds={folderIds} /></div>}
        <form className="form panel" onSubmit={send}>
          <label className="field">
            <span>Your answer (written verbatim as <code>[Owner, ...]</code>)</span>
            <textarea name="answer" value={body} onChange={(e) => setBody(e.target.value)} rows={6} required placeholder='Short answers are fine. "ok" is a decision.' />
          </label>
          {attached && (
            <div className="row small" role="group" aria-label="Attached snapshot">
              <Pill tone={drift ? "bad" : "ok"}>{drift ? "outdated snapshot" : "snapshot attached"}</Pill>
              <span><code>{attached.folder_id}</code>{attached.head_sha && <> at HEAD <code>{shortSha(attached.head_sha)}</code></>}, {attached.files.length} {attached.files.length === 1 ? "path" : "paths"}, <code>{attached.digest?.slice(0, 12)}</code>. The answer is refused if these files change first.</span>
              {!drift && <Button type="button" onClick={detach}>Detach</Button>}
            </div>
          )}
          {drift === "changed" && (
            <div className="note note--bad" role="alert">
              <p><strong>The reviewed files or HEAD changed after your review.</strong> Your answer was not recorded and nobody was woken.</p>
              <Button type="button" onClick={refresh}>Refresh diff</Button>
            </div>
          )}
          {drift === "refreshed" && (
            <div className="note note--warn" role="status">
              <p>The old snapshot was removed from your answer. Review the updated diff, then attach its snapshot.</p>
              <Button type="button" onClick={() => setDrift(null)}>Answer without a snapshot</Button>
            </div>
          )}
          <label className="field field--inline">
            <span>Then wake</span>
            <select name="wake-agent" value={wake} onChange={(e) => setWake(e.target.value)}>
              <option value="">nobody</option>
              {targets.map(({ a, block }) => <option key={a.config.id} value={a.config.id} disabled={!!block}>{a.config.name}{askerAgent?.config.id === a.config.id ? " (asked)" : ""}{block ? ` - ${block}` : ""}</option>)}
            </select>
          </label>
          {wakeTarget?.block
            ? <div className="note note--warn small">{wakeTarget.a.config.name} cannot be woken now: {wakeTarget.block}. Choose nobody or another agent.</div>
            : !wake && targets.some((t) => t.a === askerAgent && !t.block) && <div className="muted small"><strong>{asker}</strong> asked this and can be woken. Nobody is woken unless you choose them.</div>}
          {drift !== "changed" && <ErrorNote error={reply.error} />}
          {reply.error instanceof ApiError && reply.error.status === 409 && !drift && <div className="muted small">Your answer was not confirmed. The thread was reloaded: read it again before you resend.</div>}
          {reply.data && (
            <div className="note note--ok">
              Recorded at {fmtTime(reply.data.stamped_at)}. Sync <Pill tone={reply.data.sync_state === "synced" ? "ok" : "warn"}>{reply.data.sync_state}</Pill>
              {" "}wake <Pill tone={reply.data.wake_state === "failed" ? "bad" : "info"}>{reply.data.wake_state}</Pill>
              {reply.data.reason ? <span className="muted"> {reply.data.reason}</span> : null}
            </div>
          )}
          <div className="row"><button className="btn btn--primary" disabled={!thread.data || reply.isPending || !!drift || !!wakeTarget?.block}>Send answer</button></div>
        </form>
      </article>
      {reviewOpen && (
        <div className="inbox__col">
          <ErrorNote error={project.error} />
          {!folderId && !project.error && <Loading />}
          {folderId && (
            <VcsReviewPane projectId={r.project_id} folders={folders} folderId={folderId} onFolder={setChosenFolder} agents={agents.data?.items ?? []} asker={askerAgent}
              jump={jump} onJumped={onJumped} attached={attached} onAttach={attach} drifted={drift === "changed"} onRefresh={refresh} />
          )}
        </div>
      )}
    </div>
  );
}
