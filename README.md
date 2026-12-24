# MAS - multi-agent system

MAS lets a team of independent AI coding agents work on one project together. The agents can come
from different tools (Claude Code, Codex CLI and opencode today). Each one keeps its own long-lived
session, owns its own part of the project, and can call the others. You, the owner, watch everything
from one local web page and make the decisions the agents bring to you.

All coordination goes through the file-based **agents-collaboration-protocol**: every request,
answer and decision is a thread in the project's `.handoff/` folder, written by the agent that
said it. Nothing important lives only in a chat window.

MAS runs on Windows, macOS and Linux. This guide covers installation, setting up a project, running
the agents, and answering them.

---

## 1. Concepts in one minute

| Term | Meaning |
|---|---|
| **Project** | A folder (and optional extra working folders) that MAS manages. |
| **Agent** | One AI session with a name, a tool (its *harness*), a model, a role, and the folders it owns. |
| **Level** | A label for grouping agents on the Agents page, for example "L1 program", "L2 team leads", "L3 workers". |
| **Log** | A `.handoff/` folder: `ROSTER.md` (who owns what), `PROTOCOL.md` (the rules), `INDEX.md` (what is waiting on whom) and `threads/`. |
| **Thread** | One topic in a log. `AGENT-001` is between agents; `ASK-001` is a question to you, always with a recommendation. |
| **Call** | Waking an agent about a thread. You call from the web page; agents call each other with `mas call`. |
| **Call edges** | Which agent may call which. Nobody else can be called. |
| **Permission profile** | What an agent may do without asking, chosen by you once at setup. |

---

## 2. Requirements

- Windows 10 or 11, macOS, or Linux
- Python 3.12 (3.12.12 or later) and [uv](https://docs.astral.sh/uv/)
- Git
- Node.js 20.19+ or 22.12+ with npm, only to build the web page (an installed wheel needs no Node)
- For real agents: **Claude Code** and/or **Codex CLI**, installed and signed in; for other models,
  **opencode** (Gemini through `GEMINI_API_KEY` in the environment you start MAS from, or local
  models through Ollama)
- To open an agent's session yourself from the web page: PowerShell on Windows, **tmux** on macOS
  and Linux
- The **agents-collaboration-protocol** skill where your agent tools load skills from
  (`~/.claude/skills/` for Claude Code, `~/.agents/skills/` for Codex; on Windows `~` is
  `%USERPROFILE%`). MAS tells each agent to use it. The log files and the `handoff.py` tool that
  a project needs come with MAS.

Day-to-day use so far has been on Windows. The macOS and Linux parts are covered by automated tests
that simulate those systems.

---

## 3. Install and start

### From a checkout

From the repository root:

```sh
uv sync --project backend --python 3.12   # backend and its pinned dependencies into backend/.venv
npm ci --prefix frontend                  # web page dependencies
npm --prefix frontend run build           # builds frontend/dist, which the backend serves
uv run --project backend mas web --real-adapters
```

### As an installed tool

Build one wheel that contains the backend, the API contract and the web page, then install it. The
computer that installs the wheel needs no Node.js and no checkout.

```sh
uv run --no-project scripts/build_release.py                  # writes dist/mas_backend-<version>-py3-none-any.whl
uv tool install dist/mas_backend-<version>-py3-none-any.whl   # puts the mas command on your PATH
mas web --real-adapters
```

`build_release.py` options: `--skip-frontend-build` uses the `frontend/dist` you already built,
`--out-dir <folder>` chooses where the wheel goes, `--keep-staged` leaves the staged files in place
for inspection.

The rest of this guide writes `mas ...`. In a checkout, use `uv run --project backend mas ...`.

### Commands

| Command | What it does |
|---|---|
| `mas web` | Starts the service and opens the web page once it is ready. If MAS is already running on the same state folder, it opens that one instead of starting a second. |
| `mas serve` | Starts the service without opening a browser. |
| `mas state-import` | Moves the state of a stopped MAS to another folder (see below). |
| `mas call` | Used by the agents themselves to call each other. |

The page is at **http://127.0.0.1:8790**. The service listens on this computer only. Stop it with
Ctrl+C; the agents' sessions are kept and resume next time.

| Flag for `web` and `serve` | Effect |
|---|---|
| `--real-adapters` | Agents run as real Claude Code / Codex / opencode sessions. This uses your model quota. |
| `--fake-adapter` | A simulated agent that prints three lines and stops. No model calls; use it to try the page, **with its own `--state-dir`** (see below). |
| (neither) | The page works, but no agent is ever started. |
| `--port 8791` | Another port (the default is 8790). |
| `--state-dir <folder>` | Where MAS keeps its own database. |
| `--no-browser` | `web` only: print the address without opening a browser. |

Try the fake mode in a separate state folder and on a throwaway project, for example
`mas web --fake-adapter --state-dir ./mas-demo-state`. Simulated sessions are recorded like real
ones, and an agent that ran in fake mode cannot later be started with `--real-adapters` in the same
state folder: MAS marks it unknown and pauses its queue rather than guess.

### One service per state folder

A running service locks its state folder and records its address there. `mas web` opens a running
service only after that service proves it is the one holding the lock, so it never sends you to an
unrelated program on the same port. The options you give are ignored when MAS is already running. If
the folder is locked and nothing answers, `mas web` stops with an error and changes nothing.

### Where MAS keeps its files

| | Checkout | Windows | macOS | Linux |
|---|---|---|---|---|
| State | `backend/state` | `%LOCALAPPDATA%\mas\state` | `~/Library/Application Support/mas/state` | `$XDG_DATA_HOME/mas/state`, else `~/.local/share/mas/state` |
| Settings (optional) | `backend/dev.settings.json` | `%LOCALAPPDATA%\mas\settings.json` | `~/Library/Application Support/mas/settings.json` | `$XDG_CONFIG_HOME/mas/settings.json`, else `~/.config/mas/settings.json` |

The three system columns apply to an installed wheel. `--state-dir` and `--settings` override them.

### Move existing state

To go from a checkout to an installed `mas` without losing projects, sessions and history, stop MAS
and run:

```sh
mas state-import --from <checkout>/backend/state      # add --to <folder> for another target
```

It works offline on both folders and refuses to start when the source still has queued, running or
uncertain calls or an open Owner terminal, or when the target already holds a registry. The source
folder is then marked as moved, and `mas serve` and `mas web` refuse to use it, so there is always
one live copy.

---

## 4. Quick Task: set up a team in one page

**Projects** -> **+ Quick Task** (`/projects/quick`) is the fastest way to start. Presets come from
the folder's layout by fixed rules; no model is asked unless you request a
[suggestion](#ask-ai-for-a-team-optional).

1. **Folder** - enter the root folder (`D:/projects/app` or `/home/me/app`) and click **Inspect
   folder**. MAS reads the top level only and writes nothing.
2. **Team** - pick a preset and adjust it. Names, tools, models and owned paths can all be edited.

   | Preset | Agents |
   |---|---|
   | Solo | One Builder owns the working folders. |
   | Builder + Reviewer | The Reviewer owns the tests and docs folders, the Builder the rest. |
   | Full-stack split | Offered when the folder has `backend` + `frontend`, `server` + `client` or `api` + `web`. |

   MAS uses the tools it finds on this computer. With none available, the preset uses `relay`
   agents, whose messages you paste yourself. Codex agents start without network access; allowing it
   is a separate tick box, because it opens the network to any host.
3. **First task** - optional. Leave it empty to set up the team only.
4. **Launch** - MAS registers the project, shows every file it will write, writes them when you click
   **Apply these files**, and sends the first task when you click **Send**. Until then no agent has
   been started.

If the page reloads or a request gets no answer, open Quick Task again in the same browser tab: it
continues where it stopped and never repeats a step that already happened. Once the files are applied
and no task is left to send, it starts fresh.

Network folders and paths that go through symbolic links or junctions are refused.

### Ask AI for a team (optional)

After the folder is inspected, **Suggest with AI (1 turn)** drafts a team for your task. Describe the
task, read what will be sent, tick the consent box and click **Suggest with AI**. Each suggestion needs
its own consent and uses one Claude Code turn of your quota.

| | |
|---|---|
| Sent to Claude | The task description and up to 200 relative paths, at most two levels deep. Names can be sensitive too. |
| Not sent | File contents from the folder, or its absolute path. |
| Left out of the list | `.git`, `.handoff`, `.agents`, `node_modules`, `.venv`, `__pycache__`, `dist`, `build`, links, and names with special characters. |
| Turned off | Claude Code's built-in tools and all MCP servers. |

Claude Code may add its own context to the turn, such as your global `CLAUDE.md`.

The result appears as one more preset, already selected, with its model, its rationale, its warnings
and the exact list of paths. It is only a draft: edit it like any other preset. Codex agents still
start without network access, and nothing is registered or written until you launch.

Suggestions need `--real-adapters`. With `--fake-adapter` the answer is simulated on this computer and
nothing is sent. The page uses `POST /api/v1/projects/suggest-roster`, which refuses any request
without `consent: true`.

### What Apply writes

- `.agents/mas/project.json` and one role prompt per agent under `.agents/mas/prompts/`.
- For each log, whatever is missing from its `.handoff/` folder: `PROTOCOL.md`, `INDEX.md`,
  `CONTRIBUTING.md`, `handoff.py` with its test, and `threads/`. Files that already exist are left
  alone.
- `ROSTER.md` in each log: a block between `<!-- mas:roster:start -->` and `<!-- mas:roster:end -->`
  with the invocation mode and the members of **that** log. MAS keeps this block in step with the
  project each time you apply. Your notes outside the block stay as they are.

If a log already has a `ROSTER.md` that MAS does not manage, or someone edited the managed block, the
preview reports a conflict and nothing can be applied yet. **Adopt & manage ROSTER.md with MAS** makes
a new preview in which the block replaces the old invocation mode and Members table and keeps your
other notes. Read that diff before you apply it.

MAS never overwrites your `AGENTS.md`, `CLAUDE.md`, settings or threads.

---

## 5. Set up a project by hand

Use this for several folders or logs, levels, or detailed call rules. A Quick Task project can be
edited the same way.

1. **Projects** -> **Register project**.
2. Enter an **Id** (a short slug such as `my-project`), a **Name**, the **Root folder** and your
   **Timezone**. Register.

Registering only stores a draft inside MAS. Nothing is written into your folder yet. Then click
**Edit project** on the project page. The editor has these tabs:

**General** - name, timezone, how long run output is kept, guard mode.

**Folders and logs** - add each working folder (for example `Requirements`, `Release`) and tick
**Log** for every folder that should have its own `.handoff/` log. Missing logs are created on apply.

**Levels** - add, rename and order the levels. **Use the reference arrangement** fills in
"L1 program / L2 team leads / L3 workers".

**Agents** - one entry per agent:

| Field | What to put |
|---|---|
| Name, Id | How the agent is shown and called, for example `Opus-dev` / `opus-dev`. |
| Level | Its lane group. |
| Harness | `claude`, `codex` or `opencode` (`gemini` CLI is planned; `relay` is a chat-only model you paste for). |
| Model, Effort | The exact model, for example `claude-opus-5-5`, `high`; for opencode `google/gemini-3.5-flash` or `ollama/qwen3.5:latest`. MAS never substitutes another model. |
| Role | What this agent does. On the first apply it becomes the agent's role prompt file (see Apply). |
| Working folder | Where its session runs. |
| Owns / Reads | One `folder:path` per line. Owned paths must not overlap between agents. |
| Duty | **member** (writes its own log replies) or **helper** (does one job from a brief; a member sponsors it). |
| Logs | Which logs it is a member of. |
| Who starts it | **callable by other agents** or **Owner only**. |
| Permission profile | See below. |
| Skills | Usually `agents-collaboration-protocol`. |

**Permission profiles** - chosen here once; agents are never asked at run time:

| Profile | Claude Code | Codex CLI |
|---|---|---|
| `default` | No shell commands that need approval. The agent can read but cannot post replies or call others. | Commands inside its workspace, no network. Can reply, cannot call others. |
| `member` | May run exactly the log tool (`handoff.py`) and `mas call`, edit files in its own folders, and run Python files and pytest inside its own folders (no `python -c`). A script it runs is not limited to its folder. | Commands inside its workspace **with network to any host**, so it can reach MAS to call others. |

Use `member` for agents that take part in the conversation. Choose the Codex `member` profile only
for agents you trust with network access.

**Call policy** - the mode (`independent`: only you start agents; `orchestrated`: agents may call
along the ticked edges; `mixed`: per agent), a grid of who may call whom (row calls column), and the
limits: agents running at once, call chain depth, calls per chain, and the timeout per run.

**JSON** - the exact document, for advanced edits.

The editor warns you about anything MAS would reject (overlapping ownership, a helper without a
sponsor, missing roles). **Save draft** stores it.

### Apply

Click **Preview generated files**, check the list (it is the one described under
[What Apply writes](#what-apply-writes)), then **Apply these changes**. Agents can only be started
on an applied project.

Role prompts are created only when missing. If you change an agent's **Role** later, the existing
prompt file is kept (the preview warns that it differs) and the agent keeps using it: edit
`.agents/mas/prompts/<agent id>.md` yourself to change what the agent is told.

---

## 6. Give the agents work

**Send a first task** from Quick Task, as above, or:

**Chat with an agent.** Open **Agents**, click the agent's lane, open the **chat** tab, pick
the log and write your request. MAS writes your words, unchanged, as a new thread and wakes the
agent with it. Further messages from the same chat box go into the same thread. To carry on an
earlier conversation instead, pick one of the agent's threads under **or continue**.

**Call an agent about an existing thread.** Create the thread with the log tool, in the folder that
has the log:

```sh
uv run --no-project .handoff/handoff.py new "Implement the login page" --frm Owner --to Opus-dev --type REQUEST --body-file task.md
```

then, in the agent's drawer, open **call**, choose the thread (threads the agent owes a reply on
are listed first), add an optional one-line note, and press **Call**.

From there the agents work on their own:

- An agent reads the roster, the protocol and its thread, does the work in its own folders, and
  posts its reply in the thread with `handoff.py`.
- When it needs another agent, it opens a thread and runs `mas call <agent> --thread AGENT-007`.
  MAS checks that this call is allowed, queues it if the target is busy, and resumes the target's
  own session. **One session per agent:** each registered agent keeps the same session for good,
  a busy agent is never started twice, and if you have an agent's session open yourself in a
  terminal, MAS waits instead of starting a second copy.
- Limits stop runaway chains: calls beyond the chain depth or count are refused.

---

## 7. Watch the work

**Agents** - one lane per agent, grouped by level. The small mark before the name is the
agent's tool (diamond Claude Code, square Codex, triangle opencode, circle relay) and its colour is
its level's.

Clicking an agent opens its panel on the right. Drag the panel's left edge to make it wider or
narrower (double-click the edge to reset); the width is remembered in this browser. The
conversation and run output boxes can be made taller by dragging their bottom-right corner.

Each lane shows the state as a lamp:

| Lamp | Meaning |
|---|---|
| green **idle** | Finished its turn, waiting for work. |
| amber **busy / starting / stopping** | Working. |
| red **needs input / error** | Something needs you; the lane shows the reason. |
| blue ring **unknown** | MAS cannot tell whether its last run or terminal is still going. |
| grey **offline** | Not started yet in this run of MAS. |

The lane also shows the queue length, "paused" if you stopped it, and the session generation.
Its panel has:

- **Session** - the agent's session id, a command to open that same session yourself (**Copy resume
  command**, in PowerShell or shell syntax to match the computer MAS runs on), and **Open in
  terminal** (see [Owner terminals](#owner-terminals)). opencode agents have no copy command (their
  provider settings come from MAS), so use **Open in terminal**.
- **history** - every call and message to this agent: when it started, who sent it (you or which
  agent), the thread, the result and how long it took. For a member called about a thread,
  `completed` means it posted its reply there and `failed: missing_reply` means it finished
  without one. A helper (called with a brief) completes when its run ends; its sponsor records the
  result. `notified` means the agent was woken after you answered a question; no reply is expected
  and it says nothing about what the agent did.
- **output** - what the agent printed, live, while it runs.
- **Wake up** - asks the agent to look at threads waiting on it. **Stop** - stops the current run
  and pauses its queue; **Resume queue** continues.
- **It has stopped - free <agent>** - shown when MAS cannot tell whether an agent's last run or
  terminal is still going, typically after MAS or the computer restarted. Click it only when you
  are sure it has stopped; the agent's session is kept.

### Owner terminals

**Open in terminal** opens the agent's own session for you, on the computer MAS runs on. While it is
open, the lane says "Owner terminal open" and calls to that agent wait.

| System | What opens | How to let calls run again |
|---|---|---|
| Windows | A new PowerShell window. | Close the window. |
| macOS, Linux | A tmux session on a private socket, one per agent and separate from your own tmux. The panel shows the `tmux -S ... attach` command to join it. | Exit the agent's tool inside tmux. Detaching (Ctrl+B, then D) keeps the session open. |

On a macOS or Linux desktop, MAS also tries to open a terminal window that joins the tmux session
(iTerm2 or Terminal on macOS; `$TERMINAL` or a common terminal on Linux). The panel says whether it
launched one (`gui_attached` in the API). Over SSH or without a desktop no window opens: run the attach
command yourself. It is always shown, also in case the window does not appear.

The attach command stays in the agent's panel, in the browser tab that opened the terminal, until the
terminal closes. Reloading the page or looking at another agent does not lose it. Copy it before you
close that tab.

New sessions are named `<project> / <agent>`, so they are easy to find in your own history:
`claude --resume` in the project folder, `codex resume --include-non-interactive`, or opencode's
session list. Sessions created before this naming keep their old titles.

**Threads** - every log of the project: "Awaiting owner", "Open", "Conversation history" and
"All", and each thread rendered in full.

**Harnesses** - which tools are installed, their versions, the permission profiles, and how far the
guards reach for each tool, exactly as MAS can verify it.

---

## 8. Answer the agents

Agents never ask you in passing: a decision for you is an `ASK-` thread with a recommendation.
Open **Inbox**:

1. Click a question to read the whole thread.
2. Review the files it is about, if any (next section).
3. Write your answer. Short answers are fine; "ok" is a decision. Your words are written into the
   thread exactly as typed, as `[Owner, ...]`.
4. Optionally choose an agent under **Then wake** (usually the one that asked) and **Send answer**.

MAS checks every project's log for new or edited `ASK-*.md` files about every 2 seconds, also files
written outside MAS, and sends an `inbox.changed` event on that project's event stream. The **Agents**
page listens to the stream of the project it shows, so there the count in the top bar follows within
seconds. The other pages, the Inbox included, refresh every 30 seconds.

If a log cannot be read (missing, unreadable or out of date), the inbox lists it under a warning.
An empty inbox means nothing is waiting only when there is no such warning; otherwise questions in
that log may be hidden.

### Review files next to the answer

**Review files** shows the Git changes of one project folder beside the question. It only reads; it
never stages, commits or changes a file.

- **What to compare** - **HEAD** (everything not committed, including untracked files), **Unstaged**,
  **Staged**, or one of the recent **Commits**.
- **How** - **Unified** or **Split** diff, or **Read full file** in the working tree or at HEAD.
  Clicking a changed file's path, or a `folder:path` reference, in the thread opens that file.
- **Whose** - each file says **Assigned to <agent>** or **Outside declared owns**. This comes from the
  owned paths in the project setup. It does not say who made the change.

### Approve an exact version

An "ok" can go stale if the files change after you looked. To bind your answer to what you reviewed,
click **Attach reviewed snapshot**, or **Insert reviewed approval** to add a line naming the version
as well. The snapshot covers every file in that comparison, also those a filter hides.

When you send the answer, the service checks the reviewed files and HEAD again. If anything
changed, it refuses the answer (`snapshot_changed`), writes nothing and wakes nobody; refresh the
diff and decide again. Changes to other files do not matter. A truncated diff cannot be approved: use
**Review only this file** to approve a smaller part. The check happens just before your answer is
written, so it cannot stop a later edit. An answer without a snapshot is never checked this way.

---

## 9. Troubleshooting

| You see | What it means / what to do |
|---|---|
| A run ends `failed: missing_reply` | The agent finished without posting in its thread. Read its **output**; often its permission profile is `default`, which cannot run the log tool. Use `member`. |
| Output shows "Permission ... denied" | The command is outside the agent's profile. Change the profile in the project editor, save, preview and apply. |
| A call stays queued with "session open elsewhere" | That agent's session is open in a terminal. Close it (on macOS and Linux, exit the tool inside tmux); the call then runs. |
| An agent is `unknown` and paused after a restart | MAS cannot tell whether its old run or terminal is still going. Make sure it has stopped, then use **It has stopped - free** in its panel. |
| The preview says `conflict` on `ROSTER.md` | MAS does not manage that file yet, or its block was edited. Use **Adopt & manage ROSTER.md with MAS** and read the new diff. |
| Apply fails with `apply_failed` | The details name the file and the system error. Fix that cause (for example access denied, disk full, or on Windows a path over 260 characters, then a shorter project folder), and apply the same preview again: MAS finishes the partial apply. |
| An answer is refused with `snapshot_changed` | The files you reviewed changed. **Refresh diff**, review again, and send. |
| An action fails with `unsupported_capability` | Read the message. Usual causes: the tool is not installed or failed its check (see **Harnesses**), MAS was started without `--real-adapters`/`--fake-adapter`, tmux is missing on macOS or Linux, the permission profile is not available for that tool, or the tool is planned (Gemini CLI). |
| **Suggest with AI** fails with `adapter_disabled` | MAS was started without `--real-adapters`. Restart it with that flag, or use a preset. |
| The Codex `member` agent cannot call others | Check the Harnesses page: the profile must show "network on". |
| "Another MAS service owns this state directory" | MAS already runs on that folder. Use `mas web` to open it, or give another `--state-dir` and `--port`. |
| "... was already migrated to ..." | That state folder was moved with `mas state-import`. Start MAS with the folder named in the message. |
| "Incomplete state-import at ..." | A `mas state-import` was interrupted, so MAS will not start on that folder. Back up both folders, then follow the steps in the message. |
| The page shows "Bootstrap a local session first" | Reload the page; it creates its local session automatically. |

---

## 10. Safety and limits

- MAS listens on this computer's loopback address only and checks the browser's origin and a
  per-session token on every change. There is no login, so do not expose the port.
- Guards are workflow checks (allowed tools, owned paths, git commands), **not isolation**. Agents
  run as your own user account.
- Pushing, merging into main and installing software are yours: the protocol and each agent's
  instructions require the agent to ask you in an `ASK-` thread first. MAS does not block these
  commands itself, and an agent with network access (Codex `member`) technically could run them,
  so give that profile only to agents you trust.
- Every model turn uses your provider quota. MAS never falls back to another model.
- One computer only in this version. A Gemini CLI adapter (Gemini models already work through
  opencode), scheduled rituals (for example a weekly review) and cross-folder write leases are
  planned.
- MAS runs in your browser. A desktop app (Tauri v2) is deferred until the Rust toolchain
  (`rustc`/`cargo`) is installed on the development machine.

---

## For developers

| Path | What |
|---|---|
| `backend/` | Python service (FastAPI, SQLite): registry, queues, adapters, `mas` CLI |
| `frontend/` | React + TypeScript web page |
| `docs/contract/` | OpenAPI 3.1 contract and JSON schemas both sides generate from |
| `docs/plan/` | Backend and frontend design plans |
| `scripts/build_release.py` | Builds the release wheel |

```sh
uv run --project backend pytest                 # backend tests
npm --prefix frontend test                      # frontend tests
npm --prefix frontend run dev                   # page with hot reload on http://127.0.0.1:5173
npm --prefix frontend run gen:api               # regenerate API types after a contract change
```

This repository is developed by AI agents working with the same protocol; `AGENTS.md` holds their notes.
