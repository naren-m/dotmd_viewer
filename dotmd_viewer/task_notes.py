from __future__ import annotations

import re
from http import HTTPStatus
from pathlib import Path

from markdown.extensions.toc import slugify

from .tasks import CHAT_LINK, LATEST, TASK_LINE, TaskError, escape_text, project_at, render_chat, save_markdown

PROJECT_FOLDER = r"projects/[a-z0-9_][a-z0-9_-]*"
PROJECT_LINK = re.compile(rf"^\[Project notes\]\(({PROJECT_FOLDER})/README\.md\)$")
NOTE_LINK = re.compile(rf"^    - \[Status, scratch notes, and reports\]\(({PROJECT_FOLDER})/notes/(T-[0-9a-f]+)\.md\)$")
NOTE_PATH = re.compile(rf"{PROJECT_FOLDER}/(?:README\.md|notes/[a-zA-Z0-9][a-zA-Z0-9_.-]*\.md)")
STATUS_FIELDS = ("**State:** ", "**Task date:** ", "**Latest:** ", "**Active chat:** ")


def read_local(path: Path) -> bytes | None:
    if path.resolve() != path:
        raise TaskError(f"{path.name} must be a local file in the project folder.", HTTPStatus.CONFLICT)
    return path.read_bytes() if path.exists() else None


def update_status(source: str, status: str, day: str, latest: str, chat: str) -> str:
    lines = source.splitlines(keepends=True)
    heading = next((i for i, line in enumerate(lines) if line.rstrip() == "## Status"), None)
    if heading is None:
        lines.extend(("\n", "## Status\n"))
        heading = len(lines) - 1
    end = next((i for i in range(heading + 1, len(lines)) if re.match(r"^#{1,2} ", lines[i])), len(lines))
    current = [line for line in lines[heading + 1:end] if not line.startswith(STATUS_FIELDS)]
    while current and not current[0].strip():
        current.pop(0)
    active_chat = render_chat(chat, "Open Codex chat")
    lines[heading + 1:end] = [
        "\n",
        f"{STATUS_FIELDS[0]}{status}\n\n",
        f"{STATUS_FIELDS[1]}{day}\n\n",
        f"{STATUS_FIELDS[2]}{latest}\n\n",
        f"{STATUS_FIELDS[3]}{active_chat}\n\n",
        *current,
    ]
    return "".join(lines)



def save_project_page(root: Path, folder: str, project: str, anchor: str, *, linked: bool) -> None:
    project_page = root / folder / "README.md"
    previous_project = read_local(project_page)
    todo_link = f"[To-do](../../TODO.md#{anchor})" if anchor else "[To-do](../../TODO.md)"
    if previous_project is not None and not linked:
        if not previous_project.startswith(f"# {project}\n".encode()):
            raise TaskError("A different project already uses this folder.", HTTPStatus.CONFLICT)
    if previous_project is None:
        project_page.parent.mkdir(parents=True, exist_ok=True)
        save_markdown(project_page, None, f"# {project}\n\n{todo_link}\n".encode())
    elif todo_link.encode() not in previous_project:
        save_markdown(project_page, previous_project, previous_project.rstrip(b"\n") + f"\n\n{todo_link}\n".encode())

def save_task_files(todo: Path, original: bytes, draft: str, result: dict[str, str]) -> None:
    lines = draft.splitlines()
    task_id = result["id"]
    row, task = next((i, match) for i, line in enumerate(lines)
                     if (match := TASK_LINE.fullmatch(line)) and match[2] == task_id)
    project = project_at(lines, row)
    heading = lines.index(f"## {project}")
    project_end = next((i for i in range(heading + 1, len(lines)) if re.match(r"^#{1,2} ", lines[i])), len(lines))
    project_link = next((match for line in lines[heading + 1:project_end]
                         if (match := PROJECT_LINK.fullmatch(line))), None)
    end = row + 1
    while end < len(lines) and lines[end].startswith(("    ", "\t")):
        end += 1
    task_lines = lines[row + 1:end]
    note_link = next((match for line in task_lines
                      if (match := NOTE_LINK.fullmatch(line)) and match[2] == task_id), None)
    anchor = slugify(project.replace("\\", ""), "-")
    folder = project_link[1] if project_link else note_link[1] if note_link else f"projects/{anchor or 'project'}"
    if not re.fullmatch(PROJECT_FOLDER, folder):
        raise TaskError("The project name needs a letter or digit for its folder.")
    note_folder = note_link[1] if note_link else folder
    note_rel = f"{note_folder}/notes/{task_id}.md"
    if not note_link:
        lines.insert(end, f"    - [Status, scratch notes, and reports]({note_rel})")
    if not project_link:
        lines[heading + 1:heading + 1] = ["", f"[Project notes]({folder}/README.md)"]
    updated = ("\n".join(lines).rstrip("\n") + "\n").encode()
    # A retry can restore a missing note without adding a second task or link.
    latest = next((line[len(LATEST):] for line in task_lines if line.startswith(LATEST)), "")
    root = todo.parent
    note = root / note_rel
    previous_note = read_local(note)
    source = previous_note.decode() if previous_note is not None else (
        f"# {task_id} · {task[4]}\n\n[Project notes](../README.md) · [To-do](../../../TODO.md#{anchor})\n\n"
        "## Status\n\n## Scratch notes\n\n## Reports\n"
    )
    updated_note = update_status(source, result["status"], task[3], latest, result["chat"]).encode()
    save_project_page(root, folder, project, anchor, linked=bool(project_link or note_link))
    note.parent.mkdir(parents=True, exist_ok=True)
    if previous_note != updated_note:
        save_markdown(note, previous_note, updated_note)
    try:
        if updated != original:
            save_markdown(todo, original, updated)
        elif read_local(todo) != original:
            raise TaskError("TODO.md changed. Read the latest file and retry.", HTTPStatus.CONFLICT)
    except (OSError, TaskError):
        if previous_note != updated_note and read_local(note) == updated_note:
            if previous_note is None:
                note.unlink()
            else:
                save_markdown(note, updated_note, previous_note)
        raise
    result["note"] = note_rel


def list_projects(source: str) -> list[dict[str, str]]:
    projects = []
    name = ""
    for line in source.splitlines():
        if line.startswith("## "):
            name = line[3:]
        elif name and (match := PROJECT_LINK.fullmatch(line)):
            projects.append({"name": name, "note": f"{match[1]}/README.md"})
    return projects


def create_project(todo: Path, original: bytes, name: str) -> dict[str, str]:
    project = escape_text(name)
    anchor = slugify(name, "-")
    folder = f"projects/{anchor}"
    if not re.fullmatch(PROJECT_FOLDER, folder):
        raise TaskError("The project name needs a letter or digit for its folder.")
    source = original.decode()
    existing = next((item for item in list_projects(source) if item["name"] == project), None)
    if existing:
        return existing
    save_project_page(todo.parent, folder, project, anchor, linked=False)
    lines = source.rstrip("\n").splitlines()
    heading = f"## {project}"
    if heading not in lines:
        lines.extend(["", heading])
    at = lines.index(heading) + 1
    lines[at:at] = ["", f"[Project notes]({folder}/README.md)", ""]
    save_markdown(todo, original, ("\n".join(lines).rstrip("\n") + "\n").encode())
    return {"name": project, "note": f"{folder}/README.md"}


def list_tasks(source: str) -> list[dict[str, str]]:
    lines = source.splitlines()
    tasks = []
    for row, line in enumerate(lines):
        if not (match := TASK_LINE.fullmatch(line)):
            continue
        state, task_id, day, title, chat_markup = match.groups()
        item = {"id": task_id, "project": project_at(lines, row), "title": title, "date": day,
                "status": "Done" if state.lower() == "x" else "In progress", "chat": CHAT_LINK.search(chat_markup).group()}
        for detail in lines[row + 1:]:
            if not detail.startswith("    "):
                break
            if detail.startswith(LATEST):
                item["latest"] = detail[len(LATEST):]
            if (link := NOTE_LINK.fullmatch(detail)) and link[2] == task_id:
                item["note"] = f"{link[1]}/notes/{task_id}.md"
        tasks.append(item)
    return tasks
