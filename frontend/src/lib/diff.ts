// Parses the unified patch of ONE file (contract: VcsFile.patch) into hunks and rows. Pure data: the
// result is rendered as React text nodes, so nothing in a patch can become markup.

export interface DiffLine {
  kind: "ctx" | "add" | "del";
  oldNo: number | null;
  newNo: number | null;
  text: string;
  /** Git's "\ No newline at end of file" applies to this line. */
  noEol?: boolean;
}

export interface Hunk {
  header: string;
  lines: DiffLine[];
  /** A merge conflict's combined hunk (@@@): it has no single old side, so no line numbers and no split view. */
  combined: boolean;
}

export interface ParsedPatch {
  /** File-level facts Git prints before the hunks: mode changes, rename and similarity lines. */
  notes: string[];
  hunks: Hunk[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
const NOTE = /^(old mode|new mode|new file mode|deleted file mode|similarity index|dissimilarity index|rename from|rename to|copy from|copy to) /;

export function parsePatch(patch: string): ParsedPatch {
  const src = patch.split("\n");
  if (src[src.length - 1] === "") src.pop();
  const out: ParsedPatch = { notes: [], hunks: [] };
  let i = 0;
  while (i < src.length) {
    const line = src[i++];
    const combined = /^(@@@+) .* \1/.exec(line);
    if (combined) {
      const columns = combined[1].length - 1;
      const hunk: Hunk = { header: line, lines: [], combined: true };
      while (i < src.length && !src[i].startsWith("@@@") && !src[i].startsWith("diff --")) {
        const row = src[i++];
        if (row.startsWith("\\")) { markNoEol(hunk); continue; }
        const marks = row.slice(0, columns);
        // Keep the marker columns in the text: they say which side of the merge a line comes from.
        hunk.lines.push({ kind: marks.includes("+") ? "add" : marks.includes("-") ? "del" : "ctx", oldNo: null, newNo: null, text: row });
      }
      out.hunks.push(hunk);
      continue;
    }
    const h = HUNK.exec(line);
    if (!h) {
      if (NOTE.test(line)) out.notes.push(line);
      continue;
    }
    let oldNo = Number(h[1]);
    let newNo = Number(h[3]);
    // Consume by the header's counts, not by prefix: a removed "-- x" line reads as "--- x", like a file header.
    let oldLeft = Number(h[2] ?? 1);
    let newLeft = Number(h[4] ?? 1);
    const hunk: Hunk = { header: line, lines: [], combined: false };
    while (i < src.length && (oldLeft > 0 || newLeft > 0 || src[i].startsWith("\\"))) {
      const row = src[i++];
      const text = row.slice(1);
      if (row.startsWith("\\")) markNoEol(hunk);
      else if (row.startsWith("+")) { hunk.lines.push({ kind: "add", oldNo: null, newNo: newNo++, text }); newLeft--; }
      else if (row.startsWith("-")) { hunk.lines.push({ kind: "del", oldNo: oldNo++, newNo: null, text }); oldLeft--; }
      else { hunk.lines.push({ kind: "ctx", oldNo: oldNo++, newNo: newNo++, text }); oldLeft--; newLeft--; }
    }
    out.hunks.push(hunk);
  }
  return out;
}

function markNoEol(h: Hunk) {
  const last = h.lines[h.lines.length - 1];
  if (last) last.noEol = true;
}

export interface SplitRow { left: DiffLine | null; right: DiffLine | null }

/** Side-by-side rows: each run of removals is paired, in order, with the additions that follow it. */
export function splitRows(lines: DiffLine[]): SplitRow[] {
  const rows: SplitRow[] = [];
  let i = 0;
  while (i < lines.length) {
    if (lines[i].kind === "ctx") { rows.push({ left: lines[i], right: lines[i] }); i++; continue; }
    const del: DiffLine[] = [];
    const add: DiffLine[] = [];
    while (i < lines.length && lines[i].kind === "del") del.push(lines[i++]);
    while (i < lines.length && lines[i].kind === "add") add.push(lines[i++]);
    for (let k = 0; k < Math.max(del.length, add.length); k++) rows.push({ left: del[k] ?? null, right: add[k] ?? null });
  }
  return rows;
}

/** Bidirectional control characters can make code read differently from what it does; show them as text. */
export const visible = (text: string) =>
  text.replace(/[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, (c) => `<U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}>`);

export const shortSha = (sha: string) => sha.slice(0, 7);
