"""Read-only Quick Task folder inspection and deterministic project drafts."""
import re

from . import vendor_handoff
from .common import Problem
from .config import local_directory, resolve
from .scaffold import MAX_FILE, legacy_warnings

EXCLUDED = {".handoff", ".git", ".agents", "node_modules", ".venv", "__pycache__", "dist", "build"}
MODELS = {"claude": "claude-opus-5-5", "codex": "gpt-6-astra",
          "opencode": "ollama/qwen3.5:latest", "relay": "manual"}
CODEX_NOTE = ("Codex default has no network, so mas call may not reach the service. "
              "Opting into member grants outbound network access to any host.")


def ref(path):
    return dict(folder_id="root", path=path)


def read_roster(root, folders, warnings):
    try:
        path = resolve(dict(folders=folders), ref(".handoff/ROSTER.md"))
        if not path.exists():
            return None
        # Bound the input before using the trusted CLI's file-based parsers.
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            warnings.append("ROSTER.md must be a regular file of at most 2 MiB to import.")
            return None
        mode = vendor_handoff.roster_invocation_mode(root, ".handoff")
        table = vendor_handoff.roster_member_table(root, ".handoff")
    except (Problem, OSError, UnicodeError):
        warnings.append("Cannot safely read .handoff/ROSTER.md. Review it before adoption.")
        return None
    warnings.append("Existing ROSTER.md is a partial draft. Review members and permissions before adoption.")
    return dict(invocation_mode=mode["value"] if mode["status"] == "valid" else None,
                members=table[1] if table else [])


def agent(name, role, paths, harness, solo):
    relay = harness == "relay"
    return dict(id=name.lower(), name=name, level_id="team", role=role, harness=harness,
                model=MODELS[harness], cwd_folder_id="root", owns=[ref(path) for path in paths],
                reads=[ref(".")], log_ids=["main"], skills=[], log_duty="member",
                invocation="relay" if relay else "owner" if solo else "callable",
                launch_mode="manual" if relay else "managed",
                permission_profile="member" if harness in ("claude", "opencode") else "default")


def draft(project, folders, agents):
    ids = [a["id"] for a in agents]
    edges = [dict(from_agent_id=a, to_agent_id=b) for a in ids for b in ids if a != b]
    return dict(
        schema_version=1, project=project, folders=folders,
        logs=[dict(id="main", folder_id="root", relative_path=".handoff", members=ids)],
        levels=[dict(id="team", label="Team", order=0)], agents=agents,
        call_policy=dict(mode="orchestrated" if edges else "independent", allowed_edges=edges,
                         subagents="disabled", max_parallel=2, max_chain_depth=8,
                         max_calls_per_chain=32, run_timeout_seconds=3600, paid_model_fallback=False),
        guard_policy=dict(mode="guarded", protected_paths=[ref(".git"), ref(".agents")],
                          merge_by="owner", pushes="owner", review_before_merge=True, leases_enabled=False),
        rituals=[], retention=dict(output_days=7, event_days=7, capture_output=True,
                                   copy_provider_transcripts=False),
        adapter_options=dict(claude={}, codex={}, opencode={}, gemini={}))


def partitions(paths, directories):
    yield "solo", "Solo", "One builder owns the working entries.", [
        ("Builder", "Implement the task and verify the result.", paths)]
    review = [p for p in paths if p.lower() in {"test", "tests", "docs"}]
    if len(review) == len(paths):
        review = []
    yield "duo", "Builder + Reviewer", "Review changes and share feedback through the log.", [
        ("Builder", "Implement the task.", [p for p in paths if p not in review]),
        ("Reviewer", "Review the implementation and verify the result.", review)]
    for server, client in (("backend", "frontend"), ("server", "client"), ("api", "web")):
        if server in directories and client in directories:
            back, front = directories[server], directories[client]
            shared = [p for p in paths if p not in (back, front)]
            yield "fullstack", "Full-stack split", f"Separate {server} and {client} ownership.", [
                ("Backend", "Implement the server and coordinate shared changes.", [back, *shared]),
                ("Frontend", "Implement the user interface.", [front])]
            break


def project_defaults(root):
    name = root.name.strip()[:120] or "Project"
    project_id = re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")[:64] or "project"
    project = dict(id=project_id, name=name, root=root.as_posix(), timezone="UTC", archived=False)
    return project, [dict(id="root", path=project["root"])]


def inspect_folder(raw, capabilities, validator):
    root = local_directory(raw)
    project, folders = project_defaults(root)
    state = resolve(dict(folders=folders), ref(".handoff"))
    warnings = legacy_warnings(root)
    try:
        entries = sorted((p for p in root.iterdir() if p.name.casefold() not in EXCLUDED),
                         key=lambda p: (p.name.casefold(), p.name))
    except OSError as error:
        raise Problem(422, "invalid_path", "Cannot list the selected folder.") from error

    paths, directories = [], {}
    if any(c in project["root"] for c in "*?[]"):
        warnings.append("The root contains glob characters. Review harness path rules before launching.")
    for entry in entries:
        if any(c in entry.name for c in "*?[]"):
            warnings.append(f"Left {entry.name} unassigned. Glob characters may broaden harness edit rules.")
        elif (entry.is_symlink() or entry.is_junction() or any(c in entry.name for c in "\\:\r\n")
              or entry.name.casefold() in {"chatlog.md", "chat_logs"}):
            warnings.append(f"Left {entry.name} unassigned. Review this path manually.")
        else:
            paths.append(entry.name)
            if entry.is_dir():
                directories[entry.name.lower()] = entry.name
    if not paths:
        warnings.append("No assignable entries. Select or create working subfolders before saving.")

    available = {a["harness"] for a in capabilities.get("adapters", []) if a["availability"] == "available"}
    harnesses = [h for h in ("claude", "codex", "opencode") if h in available] or ["relay"]
    if "codex" in harnesses:
        warnings.append(CODEX_NOTE)
    if harnesses == ["relay"]:
        warnings.append("No executable harness is available. These drafts require manual relay.")
    result = dict(root=project["root"], suggested_id=project["id"], suggested_name=project["name"],
                  top_level_entries=[p.name for p in entries], has_handoff=state.is_dir(),
                  warnings=warnings, presets=[])
    if state.is_dir():
        roster = read_roster(root, folders, warnings)
        if roster is not None:
            result["existing_roster"] = roster

    for ident, label, description, roles in partitions(paths, directories):
        agents = [agent(*role, harnesses[i % len(harnesses)], len(roles) == 1)
                  for i, role in enumerate(roles)]
        notes = []
        for member in agents:
            if len(member["owns"]) > 256:
                notes.append(f"{member['name']} can own at most 256 entries. Review unassigned paths.")
                member["owns"] = member["owns"][:256]
        if any(a["harness"] == "codex" for a in agents):
            notes.append(CODEX_NOTE)
        if any(a["permission_profile"] == "member" for a in agents):
            notes.append("Member permissions provide workflow guards without OS isolation.")
        if harnesses != ["relay"]:
            notes.append("Confirm the suggested models are available before launching.")
        else:
            notes.append("Manual relay only. No processes will launch.")
        for member in agents:
            if not member["owns"]:
                notes.append(f"{member['name']} has no owned paths. Select or create a subfolder to allow edits.")
        try:
            config = validator.validate(draft(project, folders, agents))
        except Problem as error:
            warnings.append(f"Cannot offer {label}. {error.message}")
            continue
        result["presets"].append(dict(id=ident, label=label, description=description,
                                      config=config, warnings=notes))
    return result
