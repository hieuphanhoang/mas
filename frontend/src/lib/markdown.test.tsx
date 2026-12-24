import { render, screen } from "@testing-library/react";
import { Markdown, parseBlocks } from "./markdown";

const sample = `# \`AGENT-004\` - Backend environment

| | |
|---|---|
| **From -> To** | Opus -> Sol |
| **Status** | answered |

---

**[Opus, 2508, 0724]**

Opening comment with \`code\` and a [link](https://example.com).

\`\`\`bash
git status
\`\`\`

- one
- two
`;

test("parses headings, tables, rules, paragraphs, code and lists", () => {
  const kinds = parseBlocks(sample).map((b) => b.kind);
  expect(kinds).toEqual(["h", "table", "hr", "p", "p", "code", "list"]);
});

test("renders without emitting raw html", () => {
  render(<Markdown source={"<script>alert(1)</script> **bold** text"} />);
  expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
  expect(screen.getByText("bold").tagName).toBe("STRONG");
  expect(document.querySelector("script")).toBeNull();
});

test("only changed files and explicit folder_id:path references become file chips", () => {
  const open = vi.fn();
  const source = "`src/a.ts` `src/b.ts` `web:src/c.ts` `other:src/c.ts` `web:../secret` `web:/etc/passwd` `web:` `localhost:8790`\n\n```\nsrc/a.ts\n```";
  const links = { clickablePaths: new Set(["src/a.ts"]), folderIds: new Set(["root", "web"]) };
  const { rerender } = render(<Markdown source={source} onCodePathClick={open} {...links} />);
  expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["src/a.ts", "web:src/c.ts"]);
  screen.getAllByRole("button").forEach((b) => b.click());
  expect(open.mock.calls).toEqual([["src/a.ts"], ["web:src/c.ts"]]);
  rerender(<Markdown source={source} {...links} />);
  expect(screen.queryByRole("button")).toBeNull();
});

test("drops unsafe link schemes", () => {
  render(<Markdown source={"[x](javascript:alert(1)) [ok](https://a.b)"} />);
  expect(screen.getByText("x").tagName).toBe("SPAN");
  expect(screen.getByText("ok").tagName).toBe("A");
});
