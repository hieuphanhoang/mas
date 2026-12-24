import { psLiteral, resumeCommand, shLiteral } from "./resume";

const base = { sessionId: "abc-123", model: "claude-opus-5-5", workingFolder: "D:/temp/mas-levels" };

test("each harness gets its own resume command in the agent's folder", () => {
  expect(resumeCommand({ ...base, harness: "claude" })).toEqual({ command: "Set-Location -LiteralPath 'D:\\temp\\mas-levels'; claude --resume 'abc-123' --model 'claude-opus-5-5'" });
  expect(resumeCommand({ ...base, harness: "codex", model: "gpt-6-astra" })).toEqual({ command: "Set-Location -LiteralPath 'D:\\temp\\mas-levels'; codex resume 'abc-123'" });
});

test("opencode gets a reason instead of a command that would miss its provider settings", () => {
  const r = resumeCommand({ ...base, harness: "opencode", model: "ollama/qwen3.5:latest" });
  expect(r && "reason" in r).toBe(true);
});

test("nothing to resume without a session, a folder, or for a relay", () => {
  expect(resumeCommand({ ...base, harness: "claude", sessionId: null })).toBeNull();
  expect(resumeCommand({ ...base, harness: "claude", workingFolder: null })).toBeNull();
  expect(resumeCommand({ ...base, harness: "relay" })).toBeNull();
});

test("folder and model are literal text, never PowerShell code", () => {
  const r = resumeCommand({ ...base, harness: "claude", workingFolder: "D:/temp/$(1+1)/[a]", model: "x; Write-Output INJECTED" });
  expect(r).toEqual({ command: "Set-Location -LiteralPath 'D:\\temp\\$(1+1)\\[a]'; claude --resume 'abc-123' --model 'x; Write-Output INJECTED'" });
  expect(psLiteral("it's")).toBe("'it''s'");
  expect(psLiteral("a\u2019b")).toBe("'a\u2019\u2019b'");
  expect(psLiteral("`$x")).toBe("'`$x'");
});

const posix = { ...base, workingFolder: "/home/me/mas levels", defaultShell: "posix" as const };

test("a POSIX host gets cd && harness, with the path unchanged", () => {
  expect(resumeCommand({ ...posix, harness: "claude" })).toEqual({ command: "cd '/home/me/mas levels' && claude --resume 'abc-123' --model 'claude-opus-5-5'" });
  expect(resumeCommand({ ...posix, harness: "codex" })).toEqual({ command: "cd '/home/me/mas levels' && codex resume 'abc-123'" });
  expect(resumeCommand({ ...posix, harness: "opencode" })).toHaveProperty("reason");
});

test("folder, session and model are literal text, never POSIX shell code", () => {
  const r = resumeCommand({ ...posix, harness: "claude", workingFolder: "/tmp/it's $(id) `id` \\", sessionId: "a'; id; '", model: "$HOME" });
  expect(r).toEqual({ command: "cd '/tmp/it'\\''s $(id) `id` \\' && claude --resume 'a'\\''; id; '\\''' --model '$HOME'" });
  expect(shLiteral("a\u2019b")).toBe("'a\u2019b'"); // a curly quote is an ordinary character here
});

test("PowerShell is used when asked for and when the shell is not known", () => {
  const known = resumeCommand({ ...base, harness: "claude", defaultShell: "powershell" });
  expect(known).toEqual(resumeCommand({ ...base, harness: "claude" }));
  expect(known).toEqual({ command: expect.stringMatching(/^Set-Location -LiteralPath /) });
});
