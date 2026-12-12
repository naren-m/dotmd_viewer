from __future__ import annotations

import argparse
import json
import os
import re
import tomllib
from datetime import date
from pathlib import Path
from subprocess import run
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .tasks import CHAT_LINK, TASK_ID


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update the Markdown task board from a Codex chat.")
    parser.add_argument("command", choices=("start_working_on", "handoff", "finish_work"))
    parser.add_argument("task", help="Task title for start_working_on, or task ID for updates.")
    parser.add_argument("--url", default=os.environ.get("DOTMD_TASK_URL", "http://127.0.0.1:8000"))
    identity = parser.add_mutually_exclusive_group()
    identity.add_argument("--chat", help="Codex chat deep link. Defaults to the current Codex chat.")
    identity.add_argument("--cursor-session-id", help="Actual session ID supplied by Cursor.")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--project", help="Project heading. Defaults to the repo root name.")
    parser.add_argument("--workspace", help="Workspace name. Defaults to the repo's parent folder name.")
    parser.add_argument("--summary", help="Latest update for handoff, or final result for finish_work.")
    args = parser.parse_args(argv)

    url = urlsplit(args.url)
    if url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1"} or url.path.rstrip("/") or url.query or url.fragment or url.username:
        parser.error("Use a local HTTP URL. For a remote viewer, forward its port over SSH.")
    if args.cursor_session_id is not None:
        chat = f"cursor-session:{args.cursor_session_id}"
    else:
        chat = args.chat or f"codex://threads/{os.environ.get('CODEX_THREAD_ID', '')}"
    if not CHAT_LINK.fullmatch(chat):
        parser.error("Provide a valid Codex chat link or --cursor-session-id from Cursor.")

    data = {"chat": chat}
    if args.command == "start_working_on":
        git = run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        root = Path(git.stdout.strip()) if git.returncode == 0 else Path.cwd()
        project = args.project
        config = root / "pyproject.toml"
        if project is None and config.is_file():
            try:
                with config.open("rb") as stream:
                    project = tomllib.load(stream).get("tool", {}).get("dotmd-task", {}).get("project")
            except (OSError, tomllib.TOMLDecodeError) as error:
                parser.error(f"Could not read {config}: {error}")
            if project is not None and not isinstance(project, str):
                parser.error("tool.dotmd-task.project must be a project name.")
        data.update(project=project or root.name, workspace=args.workspace or root.parent.name,
                    root=root.name, date=args.date, title=args.task)
        endpoint = "/todos"
    else:
        if not re.fullmatch(TASK_ID, args.task) or not args.summary:
            parser.error("handoff and finish_work require a task ID and --summary.")
        data.update(action=args.command, summary=args.summary)
        endpoint = f"/todos/{args.task}/update"

    request = Request(args.url.rstrip("/") + endpoint, json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
            print(response.read().decode())
    except HTTPError as error:
        parser.exit(1, f"Task update failed (HTTP {error.code}): {error.read().decode().strip()}\n")
    except (URLError, TimeoutError) as error:
        parser.exit(1, f"Task board unavailable at {args.url}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
