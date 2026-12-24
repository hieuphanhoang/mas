import { parsePatch, splitRows, visible } from "./diff";

const head = "diff --git a/a.sql b/a.sql\nindex 1..2 100644\n--- a/a.sql\n+++ b/a.sql\n";

test("numbers both sides and never takes a removed '-- comment' for a file header", () => {
  const p = parsePatch(`${head}@@ -10,3 +10,3 @@ select\n keep\n--- old comment\n+++ new comment\n tail\n`);
  expect(p.hunks).toHaveLength(1);
  expect(p.hunks[0].lines.map((l) => [l.kind, l.oldNo, l.newNo, l.text])).toEqual([
    ["ctx", 10, 10, "keep"], ["del", 11, null, "-- old comment"], ["add", null, 11, "++ new comment"], ["ctx", 12, 12, "tail"],
  ]);
});

test("reads several hunks, default counts, file notes and a missing final newline", () => {
  const p = parsePatch(`diff --git a/x b/y\nsimilarity index 90%\nrename from x\nrename to y\n--- a/x\n+++ b/y\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n@@ -9,0 +10 @@\n+c\n`);
  expect(p.notes).toEqual(["similarity index 90%", "rename from x", "rename to y"]);
  expect(p.hunks.map((h) => h.lines.length)).toEqual([2, 1]);
  expect(p.hunks[0].lines.map((l) => !!l.noEol)).toEqual([true, false]);
  expect(p.hunks[1].lines[0].newNo).toBe(10);
});

test("a patch cut off in the middle of a hunk keeps what arrived", () => {
  expect(parsePatch(`${head}@@ -1,9 +1,9 @@\n one\n-tw`).hunks[0].lines.map((l) => l.text)).toEqual(["one", "tw"]);
});

test("a conflict's combined hunk keeps its marker columns and gets no line numbers", () => {
  const [h] = parsePatch("diff --cc f\n--- a/f\n+++ b/f\n@@@ -1,1 -1,1 +1,5 @@@\n++<<<<<<< ours\n +mine\n++=======\n+ theirs\n++>>>>>>> theirs\n").hunks;
  expect(h.combined).toBe(true);
  expect(h.lines.map((l) => [l.kind, l.newNo, l.text]).slice(0, 2)).toEqual([["add", null, "++<<<<<<< ours"], ["add", null, " +mine"]]);
});

test("split rows pair removals with the additions after them", () => {
  const { lines } = parsePatch(`${head}@@ -1,4 +1,3 @@\n a\n-b\n-c\n+B\n d\n`).hunks[0];
  expect(splitRows(lines).map((r) => [r.left?.text ?? null, r.right?.text ?? null])).toEqual([["a", "a"], ["b", "B"], ["c", null], ["d", "d"]]);
});

test("bidirectional controls are shown, not obeyed", () => {
  expect(visible("a\u202eb")).toBe("a<U+202E>b");
});
