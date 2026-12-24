"""Project one log's membership without claiming the Owner's surrounding prose."""
import re

from . import vendor_handoff
from .common import digest

START = "<!-- mas:roster:start -->"
END = "<!-- mas:roster:end -->"
MEMBERS = re.compile(r"^##\s*Members\b", re.I)


def cell(value):
    # The handoff CLI splits even escaped pipes. Keep every row on one line.
    return " ".join(value.splitlines()).replace("|", "&#124;").replace("<!--", "&lt;!--")


def roster_block(config, log):
    agents = {agent["id"]: agent for agent in config["agents"]}
    mode = config["call_policy"]["mode"]
    lines = [
        START, f"Invocation mode: {mode}", "", "## Members", "",
        "| Name | Model / harness | File access | Invoked by | Owns | Role |",
        "|---|---|---|---|---|---|",
        "| Owner | human | direct | - | - | Final decisions and approvals |",
    ]
    for member in log["members"]:
        agent = agents[member]
        access = "relay only" if agent["harness"] == "relay" else "direct"
        invoked = "Owner"
        if (mode != "independent" and agent["invocation"] == "callable"
                and agent["launch_mode"] == "managed"):
            invoked = f"mas call {member} --thread THREAD_ID --log {log['id']}"
        owns = ", ".join(f"{ref['folder_id']}:{ref['path']}" for ref in agent["owns"])
        row = [agent["name"], f"{agent['model']} / {agent['harness']}", access,
               invoked, owns or "-", agent["role"]]
        lines.append("| " + " | ".join(map(cell, row)) + " |")
    return "\n".join([*lines, END])


def block_hash(block):
    return digest(block.replace("\r\n", "\n").encode())


def without_sections(text):
    """Remove legacy metadata and member tables only. Keep unrelated Owner notes."""
    kept = []
    members = table = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped in (START, END) or vendor_handoff.invocation_mode_line_value(line) is not None:
            continue
        if MEMBERS.match(stripped):
            members = True
            continue
        if stripped.startswith("## "):
            members = False
        if members and stripped.startswith("|"):
            if table or vendor_handoff.table_cells(line)[0].lower() == "name":
                table = True
                continue
        table = False
        kept.append(line)
    return "".join(kept)


def project_roster(text, block, previous_hash, adopt):
    """Return proposed text and any conflict. The apply receipt still binds all bytes."""
    newline = "\r\n" if "\r\n" in text else "\n"
    replacement = block.replace("\n", newline)
    prefix, start, tail = text.partition(START)
    old, end, suffix = tail.partition(END)
    if not (start and end and text.count(START) == text.count(END) == 1):
        if adopt:
            notes = without_sections(text).replace(START, "").replace(END, "")
            separator = "" if not notes or notes.endswith("\n") else newline
            return notes + separator + replacement + newline, None
        return text, "ROSTER.md lacks a single managed block. Preview with adopt_roster to adopt it."

    cleaned = without_sections(prefix), without_sections(suffix)
    if cleaned != (prefix, suffix):
        if not adopt:
            return text, "Duplicate Members or Invocation mode outside the managed block. Review with adopt_roster."
        prefix, suffix = cleaned
    current = start + old + end
    current_hash = block_hash(current)
    if current_hash != previous_hash and not adopt:
        return text, "ROSTER.md managed block was edited or is untracked. Review with adopt_roster."
    if current_hash == block_hash(block):
        replacement = current
    return prefix + replacement + suffix, None
