import { STRIP_CELLS, WINDOW_MS, activityCells, collectRecent, stripCaption } from "./activity";

const now = Date.parse("2026-12-11T12:00:00Z");

test("buckets calls into 20-minute cells, newest last", () => {
  const cells = activityCells(["2026-12-11T11:55:00Z", "2026-12-11T11:50:00Z", "2026-12-11T11:30:00Z", "2026-12-11T00:10:00Z"], now);
  expect(cells).toHaveLength(STRIP_CELLS);
  expect(cells[STRIP_CELLS - 1]).toBe(2);
  expect(cells[STRIP_CELLS - 2]).toBe(1);
  expect(cells[0]).toBe(1);
});

test("skips missing, unparsable, future and older-than-12h times", () => {
  const cells = activityCells([null, undefined, "not a time", "2026-12-11T12:05:00Z", "2026-12-10T23:59:00Z"], now);
  expect(cells.every((n) => n === 0)).toBe(true);
});

// AGENT-010 #1: the strips read pages until the window is covered and never claim more than they read.
const call = (agent: string, minutesAgo: number) => ({ agent_id: agent, created_at: new Date(now - minutesAgo * 60_000).toISOString() });
const pager = (pages: ReturnType<typeof call>[][]) => {
  const asked: (string | null)[] = [];
  const fetchPage = async (cursor: string | null) => {
    asked.push(cursor);
    const i = cursor ? Number(cursor) : 0;
    return { items: pages[i], next_cursor: i + 1 < pages.length ? String(i + 1) : null };
  };
  return { asked, fetchPage };
};

test("keeps reading past a full page of newer calls until the window is covered", async () => {
  const p = pager([Array.from({ length: 100 }, () => call("b", 5)), [call("a", 60), call("b", 13 * 60)], [call("a", 14 * 60)]]);
  const r = await collectRecent(p.fetchPage, now - WINDOW_MS);
  expect(r.coverage).toBe("window");
  expect(p.asked).toEqual([null, "1"]);
  expect(r.items.filter((d) => d.agent_id === "a")).toHaveLength(1);
});

test("an exhausted list is the whole history; the page cap makes it partial", async () => {
  expect((await collectRecent(pager([[call("a", 5)]]).fetchPage, now - WINDOW_MS)).coverage).toBe("all");
  const many = pager(Array.from({ length: 5 }, () => [call("b", 5)]));
  const r = await collectRecent(many.fetchPage, now - WINDOW_MS, 3);
  expect(r.coverage).toBe("partial");
  expect(many.asked).toHaveLength(3);
});

test("only a fully read history may say no calls yet", () => {
  const fmt = (iso: string) => iso.slice(11, 16);
  const base = { recent: 0, last: null, read: 1000, fmt };
  expect(stripCaption({ ...base, state: "all" })).toBe("no calls yet");
  expect(stripCaption({ ...base, state: "window" })).toBe("none in 12h");
  expect(stripCaption({ ...base, state: "partial" })).toBe("none in the newest 1000 project calls");
  expect(stripCaption({ ...base, state: "loading" })).toBe("reading calls...");
  expect(stripCaption({ ...base, state: "error" })).toBe("call history unavailable");
  expect(stripCaption({ ...base, state: "partial", recent: 4, last: "2026-12-11T11:55:00Z" })).toBe("4+ in 12h - last 11:55");
  expect(stripCaption({ ...base, state: "window", recent: 4, last: "2026-12-11T11:55:00Z" })).toBe("4 in 12h - last 11:55");
});
