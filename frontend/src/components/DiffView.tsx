// Read-only diff and file text. Everything from the repository is rendered as React text nodes:
// files are written by agents and are untrusted content (contract: "Treat text as inert").
import { Fragment, memo, useMemo, useState, type ReactNode } from "react";
import { parsePatch, splitRows, visible, type DiffLine } from "../lib/diff";

export type DiffMode = "unified" | "split";

/** Rows drawn before the reader asks for the rest; a 256 KiB patch can hold many thousands. */
export const ROW_LIMIT = 1500;

const MARK = { ctx: " ", add: "+", del: "-" } as const;

function Code({ line, showCr }: { line: DiffLine; showCr: boolean }) {
  const cr = line.text.endsWith("\r");
  return (
    <>
      {visible(cr ? line.text.slice(0, -1) : line.text)}
      {cr && showCr && <span className="diff__meta" title="Carriage return: this line ends with CRLF"> CR</span>}
      {line.noEol && <span className="diff__meta"> (no newline at end of file)</span>}
    </>
  );
}

function More({ hidden, unit, onShow }: { hidden: number; unit: string; onShow: () => void }) {
  if (hidden <= 0) return null;
  return <div className="note note--warn small">{hidden} more {unit} not shown. <button type="button" className="linklike" onClick={onShow}>Show all</button></div>;
}

export const DiffView = memo(function DiffView({ patch, mode, label }: { patch: string; mode: DiffMode; label: string }) {
  const parsed = useMemo(() => parsePatch(patch), [patch]);
  const [all, setAll] = useState(false);
  const lines = parsed.hunks.flatMap((h) => h.lines);
  // A line-ending change is invisible as text, so mark CR when a file mixes both endings.
  const showCr = lines.some((l) => l.text.endsWith("\r")) && lines.some((l) => !l.text.endsWith("\r"));
  const split = mode === "split";

  let budget = all ? Infinity : ROW_LIMIT;
  const body: ReactNode[] = parsed.hunks.map((h, i) => {
    const shown = h.lines.slice(0, Math.max(0, budget));
    budget -= shown.length;
    if (!shown.length && h.lines.length) return null;
    return (
      <Fragment key={i}>
        <tr className="diff__hunk"><td colSpan={4}>{visible(h.header)}</td></tr>
        {split && !h.combined
          ? splitRows(shown).map((r, k) => (
              <tr key={k}>
                <td className="diff__no">{r.left?.oldNo}</td>
                <td className={`diff__code ${r.left ? `diff__code--${r.left.kind}` : "diff__code--none"}`}>
                  {r.left && <><span className="diff__mark">{MARK[r.left.kind]}</span><Code line={r.left} showCr={showCr} /></>}
                </td>
                <td className="diff__no">{r.right?.newNo}</td>
                <td className={`diff__code ${r.right ? `diff__code--${r.right.kind}` : "diff__code--none"}`}>
                  {r.right && <><span className="diff__mark">{MARK[r.right.kind]}</span><Code line={r.right} showCr={showCr} /></>}
                </td>
              </tr>
            ))
          : shown.map((l, k) => (
              <tr key={k}>
                {!h.combined && <><td className="diff__no">{l.oldNo}</td><td className="diff__no">{l.newNo}</td></>}
                <td className={`diff__code diff__code--${l.kind}`} colSpan={h.combined ? 4 : 2}>
                  {!h.combined && <span className="diff__mark">{MARK[l.kind]}</span>}<Code line={l} showCr={showCr} />
                </td>
              </tr>
            ))}
      </Fragment>
    );
  });

  return (
    <div>
      {parsed.notes.length > 0 && <div className="diff__notes">{parsed.notes.map((n, i) => <div key={i}>{visible(n)}</div>)}</div>}
      {parsed.hunks.some((h) => h.combined) && <div className="muted small">Merge conflict: the leading columns show how each line differs from each side, so it is not split.</div>}
      {parsed.hunks.length === 0 && parsed.notes.length === 0 && <div className="muted small">No text changes.</div>}
      {parsed.hunks.length > 0 && (
        <div className="diff__wrap">
          <table className={`diff ${split ? "diff--split" : "diff--unified"}`} aria-label={`${label}, ${mode} diff`}>
            <colgroup>{split
              ? <><col className="diff__colno" /><col /><col className="diff__colno" /><col /></>
              : <><col className="diff__colno" /><col className="diff__colno" /><col /><col /></>}
            </colgroup>
            <tbody>{body}</tbody>
          </table>
        </div>
      )}
      <More hidden={all ? 0 : lines.length - ROW_LIMIT} unit="diff lines" onShow={() => setAll(true)} />
    </div>
  );
});

/** A whole file as line-numbered text. */
export const FileText = memo(function FileText({ text, label }: { text: string; label: string }) {
  const [all, setAll] = useState(false);
  const lines = useMemo(() => {
    const l = text.split(/\r?\n/);
    if (l[l.length - 1] === "") l.pop();
    return l;
  }, [text]);
  if (!lines.length) return <div className="muted small">The file is empty.</div>;
  return (
    <div>
      <div className="diff__wrap">
        <table className="diff diff--file" aria-label={label}>
          <colgroup><col className="diff__colno" /><col /></colgroup>
          <tbody>{(all ? lines : lines.slice(0, ROW_LIMIT)).map((l, i) => <tr key={i}><td className="diff__no">{i + 1}</td><td className="diff__code">{visible(l)}</td></tr>)}</tbody>
        </table>
      </div>
      <More hidden={all ? 0 : lines.length - ROW_LIMIT} unit="lines" onShow={() => setAll(true)} />
    </div>
  );
});
