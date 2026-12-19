// Activity strip on an agent lane: calls made in the last 12 hours, bucketed into 20-minute cells.

export const STRIP_CELLS = 36;
const CELL_MS = 20 * 60_000;
export const WINDOW_MS = STRIP_CELLS * CELL_MS;
/** At most this many pages of the project's call list are read for the strips. */
export const MAX_PAGES = 10;

/** Counts per cell, oldest first; the last cell is the current 20 minutes. Bad or future times are skipped. */
export function activityCells(times: (string | null | undefined)[], now: number): number[] {
  const cells = new Array<number>(STRIP_CELLS).fill(0);
  for (const t of times) {
    if (!t) continue;
    const age = now - Date.parse(t);
    if (Number.isNaN(age) || age < 0 || age >= WINDOW_MS) continue;
    cells[STRIP_CELLS - 1 - Math.floor(age / CELL_MS)] += 1;
  }
  return cells;
}

type Page<T> = { items: T[]; next_cursor: string | null };

/** What the strips can claim (AGENT-010 #1): "all" = the whole call history was read, "window" = every
 *  call made since the window start was read, "partial" = the page cap stopped the read earlier. */
export type Coverage = "all" | "window" | "partial";
export type RecentCalls<T> = { items: T[]; coverage: Coverage };

/** Reads the project's call list (newest created first, per the contract) page by page until a page
 *  reaches a call created before `since`, the list ends, or `maxPages` pages have been read. */
export async function collectRecent<T extends { created_at: string }>(
  fetchPage: (cursor: string | null) => Promise<Page<T>>,
  since: number,
  maxPages = MAX_PAGES,
): Promise<RecentCalls<T>> {
  const items: T[] = [];
  let cursor: string | null = null;
  for (let n = 0; n < maxPages; n += 1) {
    const page: Page<T> = await fetchPage(cursor);
    items.push(...page.items);
    if (!page.next_cursor) return { items, coverage: "all" };
    if (page.items.some((d) => Date.parse(d.created_at) < since)) return { items, coverage: "window" };
    cursor = page.next_cursor;
  }
  return { items, coverage: "partial" };
}

/** The caption under a lane's strip. Says "no calls yet" only when the whole history was read. */
export function stripCaption(o: {
  state: "loading" | "error" | Coverage;
  recent: number;
  last: string | null;
  read: number;
  fmt: (iso: string) => string;
}): string {
  const { state, recent, last, read, fmt } = o;
  if (state === "loading") return "reading calls...";
  if (state === "error") return "call history unavailable";
  if (state === "partial") return recent ? `${recent}+ in 12h - last ${fmt(last!)}` : `none in the newest ${read} project calls`;
  if (recent) return `${recent} in 12h - last ${fmt(last!)}`;
  if (last) return `none in 12h - last ${fmt(last)}`;
  return state === "all" ? "no calls yet" : "none in 12h";
}
