from __future__ import annotations

import os
import re
from datetime import date
from http import HTTPStatus
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

TASK_ID = r"T-[0-9a-f]{4,32}"
CODEX_CHAT = r"codex://threads/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
CURSOR_CHAT = r"cursor-session:[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
CHAT_LINK = re.compile(rf"{CODEX_CHAT}|{CURSOR_CHAT}")
TASK_LINE = re.compile(
    rf"^- \[([ xX])\] \*\*({TASK_ID})\*\* · (\d{{4}}-\d{{2}}-\d{{2}}) · (.+) · "
    rf"(\[(?:Active )?Codex chat\]\({CODEX_CHAT}\)|Cursor session: `{CURSOR_CHAT}`)$"
)
LATEST = "    - Latest: "


class TaskError(ValueError):
    def __init__(self, message: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.status = status


def save_markdown(path: Path, original: bytes | None, draft: bytes) -> None:
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            output.write(draft)
        if original is None:
            try:
                os.link(temp, path)
            except FileExistsError as error:
                raise TaskError(f"{path.name} already exists. Retry with the latest file.", HTTPStatus.CONFLICT) from error
            return
        if path.is_symlink() or path.read_bytes() != original:
            raise TaskError(f"{path.name} changed. Read the latest file and retry.", HTTPStatus.CONFLICT)
        temp.chmod(path.stat().st_mode & 0o777)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def field(data: dict, name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > 1000 or len(value.splitlines()) != 1:
        raise TaskError(f"{name} must be a nonempty single line of at most 1000 characters.")
    return value.strip()


def escape_text(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)


def render_chat(chat: str, label: str) -> str:
    if chat.startswith("cursor-session:"):
        return f"Cursor session: `{chat}`"
    return f"[{label}]({chat})"


def insert_task(lines: list[str], project: str, status: str, block: list[str]) -> None:
    heading = f"## {project}"
    if heading not in lines:
        lines.extend(["", heading, ""])
    start = lines.index(heading) + 1
    end = next((i for i in range(start, len(lines)) if re.match(r"^#{1,2} ", lines[i])), len(lines))
    section = f"### {status}"
    if section not in lines[start:end]:
        lines[end:end] = ["", section, "", *block, ""]
        return
    i = lines.index(section, start, end) + 1
    if i < len(lines) and not lines[i]:
        i += 1
    lines[i:i] = [*block, ""]


def project_at(lines: list[str], index: int) -> str:
    return next((line[3:] for line in reversed(lines[:index]) if line.startswith("## ")), "")


def change_task(source: str, task_id: str | None, data: dict) -> tuple[str, dict[str, str]]:
    chat = field(data, "chat")
    if not CHAT_LINK.fullmatch(chat):
        raise TaskError("chat must be a Codex deep link or cursor-session:<session-id>.")
    lines = source.splitlines()
    matches = [(i, match) for i, line in enumerate(lines) if (match := TASK_LINE.fullmatch(line))]
    if task_id is None:
        project = escape_text(field(data, "project"))
        title = escape_text(field(data, "title"))
        workspace = escape_text(field(data, "workspace"))
        root = escape_text(field(data, "root"))
        day = field(data, "date")
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except ValueError as error:
            raise TaskError("date must be YYYY-MM-DD.") from error
        for i, match in matches:
            if match[3] == day and match[4] == title and project_at(lines, i) == project:
                status = "Done" if match[1].lower() == "x" else "In progress"
                return source, {"id": match[2], "status": status, "chat": CHAT_LINK.search(match[5]).group()}
        task_id = f"T-{uuid4().hex[:12]}"
        existing = {match[2] for _, match in matches}
        while task_id in existing:
            task_id = f"T-{uuid4().hex[:12]}"
        status = "In progress"
        latest = "Started work."
        notes = [f"    - Workspace: {workspace} · Root folder: {root}"]
    else:
        found = [(i, match) for i, match in matches if match[2] == task_id]
        if not found:
            raise TaskError(f"Task {task_id} was not found.", HTTPStatus.NOT_FOUND)
        if len(found) != 1:
            raise TaskError(f"Task {task_id} appears more than once.", HTTPStatus.CONFLICT)
        i, match = found[0]
        state, _, day, title, chat_markup = match.groups()
        owner = CHAT_LINK.search(chat_markup).group()
        project = project_at(lines, i)
        if not project:
            raise TaskError(f"Task {task_id} has no project heading.", HTTPStatus.CONFLICT)
        action = field(data, "action")
        latest = escape_text(field(data, "summary"))
        if action in {"finish_work", "update"}:
            if chat != owner:
                raise TaskError("The active chat must update this task. Hand it off first.", HTTPStatus.CONFLICT)
            if action == "update" and state.lower() == "x":
                raise TaskError("A finished task cannot be updated.", HTTPStatus.CONFLICT)
            status = "Done" if action == "finish_work" else "In progress"
        elif action == "handoff":
            if state.lower() == "x":
                raise TaskError("A finished task cannot be handed off.", HTTPStatus.CONFLICT)
            status = "In progress"
        else:
            raise TaskError("action must be handoff, update, or finish_work.")
        end = i + 1
        while end < len(lines) and lines[end].startswith(("    ", "\t")):
            end += 1
        notes = [line for line in lines[i + 1:end] if not line.startswith(LATEST)]
        if end < len(lines) and not lines[end]:
            end += 1
        del lines[i:end]
    check = "x" if status == "Done" else " "
    active_chat = render_chat(chat, "Active Codex chat")
    block = [f"- [{check}] **{task_id}** · {day} · {title} · {active_chat}", LATEST + latest, *notes]
    insert_task(lines, project, status, block)
    return "\n".join(lines).rstrip("\n") + "\n", {"id": task_id, "status": status, "chat": chat}
