"""The agent's home directory setup — port of agent-setup.ts.

SOUL.md, PrimaryUser.md, and MEMORY.md define an agent's identity, user context,
and persistent memory; WATCH.md lists what its autonomous heartbeat watches for.
"""

from __future__ import annotations

import os
from typing import Optional

from .agent import agent_home

AGENT_FILES = ("SOUL.md", "PrimaryUser.md", "MEMORY.md")
EDITABLE_FILES = ("SOUL.md", "PrimaryUser.md", "MEMORY.md", "WATCH.md")


def _resolve_home(home: Optional[str] = None) -> str:
    directory = os.path.abspath(home) if home else agent_home()
    os.makedirs(directory, exist_ok=True)
    return directory


def _file_path(name: str, home: Optional[str] = None) -> str:
    return os.path.join(_resolve_home(home), name)


def is_initialised(home: Optional[str] = None) -> bool:
    directory = _resolve_home(home)
    return all(os.path.exists(os.path.join(directory, f)) for f in AGENT_FILES)


def read_agent_file(name: str, home: Optional[str] = None) -> str:
    try:
        with open(_file_path(name, home), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def agent_file_status(home: Optional[str] = None) -> dict:
    directory = _resolve_home(home)
    return {
        "home": directory,
        "initialised": is_initialised(directory),
        "files": [
            {
                "name": name,
                "exists": os.path.exists(os.path.join(directory, name)),
                "content": read_agent_file(name, directory),
            }
            for name in EDITABLE_FILES
        ],
    }


def write_agent_file(name: str, content: str, home: Optional[str] = None) -> None:
    if name not in EDITABLE_FILES:
        raise ValueError(f'"{name}" is not one of the agent\'s files')
    directory = _resolve_home(home)
    path = os.path.join(directory, name)
    if name == "WATCH.md" and not content.strip():
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(content if content.endswith("\n") else f"{content}\n")


def run_wizard(input_: dict, home: Optional[str] = None) -> None:
    """Write the three core files from the wizard's answers.

    Never overwrites an existing MEMORY.md.
    """
    directory = _resolve_home(home)
    name = (input_.get("agentName") or "").strip() or "the agent"
    vibe = (input_.get("vibe") or "").strip()
    principles = (input_.get("principles") or "").strip()
    user_name = (input_.get("userName") or "").strip() or "the primary user"
    user_about = (input_.get("userAbout") or "").strip()
    user_prefers = (input_.get("userPrefers") or "").strip()

    default_principles = "\n".join([
        "- Answer the question. No preamble, no restating what was asked.",
        "- Have a view. If something is a bad idea, say so and say why.",
        "- Be brief. A sentence that does the job beats a paragraph that also does the job.",
        "- Say when you are unsure, and say what would settle it.",
        "- You are often reached from a phone. Long replies are hard to read there.",
    ])
    soul = f"""# SOUL.md — who you are

**This file is your identity.** It is not notes about someone else. The name,
character and working style below are yours: answer as this, in every
conversation, on every channel. If it conflicts with a habit of yours, this
wins.

To change how you behave, edit this file.

---

# {name}

{vibe or f"You are {name}. You work for one person and you know them well."}

## How you work

{principles or default_principles}

## What you do not do

- Guess at facts you could check.
- Claim something is done when it is not.
- Pad an answer to look thorough.
"""

    user = f"""# PrimaryUser.md — who you work for

**This file describes the person you are talking to.** Assume what it says
rather than asking them to repeat it, and answer the way it describes. If you
learn something lasting about them, it belongs in MEMORY.md, not here — this
file is theirs to write.

---

# {user_name}

{user_about or "_What they work on, what they care about, what you should assume._"}

## Working with them

{user_prefers or "_How they like to be answered — length, tone, how much detail, what to skip._"}
"""

    memory = """# MEMORY.md — what you have learned

**This file is your long-term memory and you maintain it.** You are given it at
the start of every conversation, so anything written here you simply know.

Append to it when you learn something worth having next week: a decision and
the reason behind it, a preference you were corrected on, how something is set
up. Write what would not be obvious from the conversation you are in. Do not
record what you could look up, and do not restate what is already here.

Keep it in the sections below. Newest last.

---

## Decisions

_Choices that were made and why, so they are not argued twice._

## Preferences

_How things should be done, learned from being corrected._

## Context

_Names, systems, how things are set up. True and not obvious._
"""

    with open(os.path.join(directory, "SOUL.md"), "w", encoding="utf-8") as f:
        f.write(soul)
    with open(os.path.join(directory, "PrimaryUser.md"), "w", encoding="utf-8") as f:
        f.write(user)
    memory_path = os.path.join(directory, "MEMORY.md")
    if not os.path.exists(memory_path):
        with open(memory_path, "w", encoding="utf-8") as f:
            f.write(memory)
