from __future__ import annotations

import argparse
import html
import json
import re
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, quote, unquote, urlsplit

import markdown
from pygments.formatters import HtmlFormatter

from .task_notes import NOTE_PATH, create_project, list_projects, list_tasks, read_local, save_task_files
from .tasks import TASK_ID, TaskError, change_task, field, save_markdown

MARKDOWN_SUFFIXES = {".md", ".markdown"}
MD_LINK_RE = re.compile(r"(\[[^\]]+\]\()([^)]+)(\))")
MERMAID_FENCE_RE = re.compile(r"```mermaid[ \t]*\r?\n(.*?)```", re.DOTALL)
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@12.1.0/dist/mermaid.esm.min.mjs"
TODO_URL = "/view/TODO.md"
TASK_READ_URL = re.compile(rf"/todos(?:/({TASK_ID}))?")
TASK_UPDATE_URL = re.compile(rf"/todos/({TASK_ID})/update")


def is_markdown(path: Path) -> bool:
    return path.suffix.lower() in MARKDOWN_SUFFIXES


def safe_path(root: Path, rel: str) -> Path | None:
    rel_path = Path(unquote(rel))
    if rel_path.is_absolute() or ".." in rel_path.parts:
        return None
    logical = root / rel_path
    try:
        parent = logical.parent.resolve(strict=True)
        parent.relative_to(root)
        target = logical.resolve(strict=True)
    except (OSError, ValueError):
        return None
    # A file symlink published in the root may point outside it.
    # A symlink directory must not, or the URL can walk out of the tree.
    if not logical.is_symlink():
        try:
            target.relative_to(root)
        except ValueError:
            return None
    if not target.is_file() or not is_markdown(logical) or not is_markdown(target):
        return None
    return logical


def rewrite_markdown_links(text: str, root: Path, current: Path) -> str:
    def replace(match: re.Match[str]) -> str:
        prefix, href, suffix = match.groups()
        parts = urlsplit(href.strip())
        if parts.scheme or parts.netloc or href.startswith(("/", "#")):
            return match.group(0)
        target = (current.parent / parts.path).resolve()
        try:
            rel = target.relative_to(root)
        except ValueError:
            return match.group(0)
        if not is_markdown(target):
            return match.group(0)
        fragment = f"#{parts.fragment}" if parts.fragment else ""
        return f"{prefix}/view/{quote(rel.as_posix())}{fragment}{suffix}"

    return MD_LINK_RE.sub(replace, text)


def lift_mermaid_fences(text: str) -> tuple[str, list[str]]:
    diagrams: list[str] = []

    def replace(match: re.Match[str]) -> str:
        diagrams.append(match.group(1).strip("\r\n"))
        return f"\n\nMERMAIDBLOCK{len(diagrams) - 1}END\n\n"

    return MERMAID_FENCE_RE.sub(replace, text), diagrams


def restore_mermaid_blocks(rendered: str, diagrams: list[str]) -> str:
    for index, diagram in enumerate(diagrams):
        token = f"MERMAIDBLOCK{index}END"
        block = f'<pre class="mermaid">{html.escape(diagram)}</pre>'
        rendered = rendered.replace(f"<p>{token}</p>", block).replace(token, block)
    return rendered


def render_markdown(text: str, root: Path, current: Path) -> str:
    text, diagrams = lift_mermaid_fences(text)
    text = rewrite_markdown_links(html.escape(html.unescape(text), quote=False), root, current)
    rendered = markdown.markdown(
        text,
        extensions=["extra", "tables", "fenced_code", "codehilite", "sane_lists", "toc"],
        extension_configs={"codehilite": {"guess_lang": False}},
    )
    return restore_mermaid_blocks(rendered, diagrams)


def mermaid_script(body: str) -> str:
    if '<pre class="mermaid">' not in body:
        return ""
    return f"""<script type="module">
import mermaid from "{MERMAID_URL}";
mermaid.initialize({{ startOnLoad: false, securityLevel: "strict" }});
await mermaid.run({{ querySelector: ".mermaid" }});
</script>
"""


def page(title: str, root: Path, body: str, current: str = "") -> bytes:
    css = HtmlFormatter().get_style_defs(".codehilite")
    path = f"<span>{html.escape(current)}</span>" if current else ""
    return f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body {{ margin: 0; font: 16px/1.55 system-ui, sans-serif; color: #24292f; background: #fff; }}
nav {{ position: sticky; top: 0; display: flex; gap: 1rem; padding: .75rem 1rem; border-bottom: 1px solid #d0d7de; background: #f6f8fa; }}
nav a {{ color: #0969da; text-decoration: none; font-weight: 600; }}
nav span {{ color: #57606a; overflow-wrap: anywhere; }}
main {{ max-width: 920px; margin: 0 auto; padding: 2rem 1rem; }}
textarea {{ box-sizing: border-box; width: 100%; min-height: 55vh; font: 1rem monospace; }}
a {{ color: #0969da; }}
table {{ border-collapse: collapse; width: 100%; display: block; overflow-x: auto; }}
th, td {{ border: 1px solid #d0d7de; padding: .4rem .6rem; }}
tr:nth-child(even) {{ background: #f6f8fa; }}
pre, code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }}
pre {{ overflow-x: auto; padding: 1rem; background: #f6f8fa; border-radius: 6px; }}
pre.mermaid {{ background: transparent; padding: 0; text-align: center; }}
blockquote {{ border-left: .25rem solid #d0d7de; margin-left: 0; padding-left: 1rem; color: #57606a; }}
{css}
</style>
<nav><a href="/">Index</a><span>{html.escape(str(root))}</span>{path}</nav>
<main>{body}</main>
{mermaid_script(body)}
</html>
""".encode()


def make_handler(root: Path, *, edit_todo: bool = False) -> type[BaseHTTPRequestHandler]:
    root = root.resolve()
    todo = root / "TODO.md"
    save_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def send_bytes(self, status: HTTPStatus, body: bytes, content_type: str, *, board: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if board:
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "script-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def not_found(self) -> None:
            self.send_bytes(HTTPStatus.NOT_FOUND, b"not found\n", "text/plain; charset=utf-8")

        def show_todo(self, status: HTTPStatus, body: str) -> None:
            self.send_bytes(status, page(todo.name, root, body, todo.name), "text/html; charset=utf-8", board=True)

        def todo_available(self) -> bool:
            return self.local_host() and not todo.is_symlink() and todo.is_file()

        def local_host(self) -> bool:
            host = self.headers.get("Host", "")
            return re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host) is not None

        def send_json(self, status: HTTPStatus, result: dict) -> None:
            self.send_bytes(status, json.dumps(result).encode(), "application/json", board=True)

        def json_body(self, limit: int) -> dict:
            if self.headers.get("Origin") is not None or self.headers.get_content_type() != "application/json":
                raise TaskError("Send JSON from a local agent or an SSH tunnel.", HTTPStatus.FORBIDDEN)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= limit:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError
            return data

        def workspace_note(self, rel: str, data: dict | None = None) -> dict[str, str]:
            if not NOTE_PATH.fullmatch(rel):
                raise TaskError("Unknown note path.", HTTPStatus.NOT_FOUND)
            file = root / rel
            source = read_local(file)
            version = sha256(source).hexdigest() if source is not None else None
            if data is None:
                if source is None:
                    raise TaskError("Note was not found.", HTTPStatus.NOT_FOUND)
                return {"path": rel, "version": version, "markdown": source.decode()}
            if read_local(root / Path(*Path(rel).parts[:2]) / "README.md") is None:
                raise TaskError("Create the project before adding notes.", HTTPStatus.NOT_FOUND)
            if "version" not in data or not isinstance(data.get("markdown"), str):
                raise TaskError("Send markdown and the version from GET. Use null when creating a note.")
            if data["version"] != version:
                raise TaskError("Note changed. Read the latest Markdown and merge your edits.", HTTPStatus.CONFLICT)
            draft = data["markdown"].encode()
            if draft != source:
                file.parent.mkdir(parents=True, exist_ok=True)
                save_markdown(file, source, draft)
            return {"path": rel, "version": sha256(draft).hexdigest()}

        def workspace_request(self, path: str, *, write: bool = False) -> None:
            try:
                if not edit_todo or not self.todo_available():
                    raise TaskError("Task workspace is not available.", HTTPStatus.NOT_FOUND)
                data = self.json_body(1024 * 1024 if path.startswith("/notes/") else 16 * 1024) if write else None
                with save_lock:
                    if path == "/projects":
                        original = todo.read_bytes()
                        result = (create_project(todo, original, field(data, "name")) if write
                                  else {"projects": list_projects(original.decode())})
                    elif path.startswith("/notes/"):
                        result = self.workspace_note(unquote(path.removeprefix("/notes/")), data)
                    else:
                        tasks = list_tasks(todo.read_text(encoding="utf-8"))
                        task_id = path.removeprefix("/todos/")
                        if path == "/todos":
                            result = {"tasks": tasks}
                        else:
                            result = next((task for task in tasks if task["id"] == task_id), None)
                            if result is None:
                                raise TaskError(f"Task {task_id} was not found.", HTTPStatus.NOT_FOUND)
                self.send_json(HTTPStatus.OK, result)
            except TaskError as error:
                self.send_json(error.status, {"error": str(error)})
            except ValueError:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON request or Markdown encoding."})
            except OSError:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not read or save workspace files."})

        def post_task(self, task_id: str | None) -> None:
            try:
                data = self.json_body(16 * 1024)
                with save_lock:
                    original = todo.read_bytes()
                    source = original.decode()
                    draft, result = change_task(source, task_id, data)
                    save_task_files(todo, original, draft, result)
                status = HTTPStatus.CREATED if task_id is None and draft != source else HTTPStatus.OK
            except TaskError as error:
                status, result = error.status, {"error": str(error)}
            except ValueError:
                status, result = HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON request or board encoding."}
            except OSError:
                status, result = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not read or save TODO.md."}
            self.send_json(status, result)

        def do_POST(self) -> None:
            if self.path == "/projects" or self.path.startswith("/notes/"):
                self.workspace_request(self.path, write=True)
                return
            update = TASK_UPDATE_URL.fullmatch(self.path)
            if edit_todo and self.todo_available() and (self.path == "/todos" or update):
                self.post_task(update[1] if update else None)
                return
            if not edit_todo or self.path != TODO_URL or not self.todo_available():
                self.not_found()
                return
            if self.headers.get("Origin") != f"http://{self.headers['Host']}":
                self.show_todo(HTTPStatus.FORBIDDEN, "<p>Open the task board directly to save changes.</p>")
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024 * 1024 or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError
                fields = parse_qs(self.rfile.read(size).decode(), keep_blank_values=True, errors="strict", max_num_fields=2)
                draft = fields["markdown"][0].replace("\r\n", "\n")
                version = fields["version"][0]
            except (ValueError, KeyError):
                self.show_todo(HTTPStatus.BAD_REQUEST, "<p>Invalid save request.</p>")
                return

            with save_lock:
                try:
                    original = todo.read_bytes()
                    if sha256(original).hexdigest() != version:
                        raise TaskError("TODO.md changed.", HTTPStatus.CONFLICT)
                    save_markdown(todo, original, draft.encode())
                except TaskError:
                    self.show_todo(HTTPStatus.CONFLICT, f'<p>TODO.md changed. Copy your draft and <a href="{TODO_URL}?edit">reopen the editor</a> to merge it.</p><textarea readonly aria-label="Unsaved draft">\n{html.escape(draft)}</textarea>')
                    return
                except OSError:
                    self.show_todo(HTTPStatus.INTERNAL_SERVER_ERROR, f'<p>Could not save TODO.md. Copy your draft and try again.</p><textarea readonly aria-label="Unsaved draft">\n{html.escape(draft)}</textarea>')
                    return
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", TODO_URL)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            path = url.path
            if edit_todo and not self.local_host():
                self.not_found()
                return
            if path == "/projects" or path.startswith("/notes/") or TASK_READ_URL.fullmatch(path):
                self.workspace_request(path)
                return
            if edit_todo and path == TODO_URL:
                if not self.todo_available():
                    self.not_found()
                    return
                try:
                    source = todo.read_bytes()
                    text = source.decode()
                except (OSError, UnicodeError):
                    self.show_todo(HTTPStatus.INTERNAL_SERVER_ERROR, "<p>Could not read TODO.md as UTF-8.</p>")
                    return
                if url.query == "edit":
                    body = f'<form method="post" action="{TODO_URL}"><input type="hidden" name="version" value="{sha256(source).hexdigest()}"><textarea name="markdown" aria-label="Task board Markdown" autofocus>\n{html.escape(text)}</textarea><button>Save</button> <a href="{TODO_URL}">Cancel</a></form>'
                else:
                    rendered = render_markdown(text, root, todo)
                    rendered = re.sub(r'(<li>(?:<p>)?)\[([ xX])\] ', lambda m: m[1] + ('<input type="checkbox" disabled> ' if m[2] == ' ' else '<input type="checkbox" disabled checked> '), rendered)
                    body = f'<a href="{TODO_URL}?edit">Edit</a>{rendered}'
                self.show_todo(HTTPStatus.OK, body)
                return
            if path == "/healthz":
                self.send_bytes(HTTPStatus.OK, b"ok\n", "text/plain; charset=utf-8")
                return
            if path == "/":
                files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and is_markdown(p))
                items = "\n".join(
                    f'<li><a href="/view/{quote(name)}">{html.escape(name)}</a></li>' for name in files
                )
                self.send_bytes(HTTPStatus.OK, page("Markdown files", root, f"<h1>Markdown files</h1><ul>{items}</ul>"), "text/html; charset=utf-8")
                return
            if path.startswith("/raw/"):
                file_path = safe_path(root, path.removeprefix("/raw/"))
                if not file_path:
                    self.not_found()
                    return
                body = file_path.read_text(encoding="utf-8", errors="replace").encode()
                self.send_bytes(HTTPStatus.OK, body, "text/markdown; charset=utf-8")
                return
            if path.startswith("/view/"):
                file_path = safe_path(root, path.removeprefix("/view/"))
                if not file_path:
                    self.not_found()
                    return
                text = file_path.read_text(encoding="utf-8", errors="replace")
                body = render_markdown(text, root, file_path)
                rel = file_path.relative_to(root).as_posix()
                raw_url = f"/raw/{quote(rel)}"
                copy_button = f"""
<button type="button" data-copy-source="{html.escape(raw_url, quote=True)}">Copy markdown</button>
<script>
document.querySelector("[data-copy-source]")?.addEventListener("click", async (event) => {{
  const button = event.currentTarget;
  const response = await fetch(button.dataset.copySource);
  await navigator.clipboard.writeText(await response.text());
  button.textContent = "Copied";
  setTimeout(() => button.textContent = "Copy markdown", 1200);
}});
</script>
"""
                body = copy_button + body
                self.send_bytes(HTTPStatus.OK, page(rel, root, body, rel), "text/html; charset=utf-8")
                return
            self.not_found()

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Serve markdown files from a directory.")
    parser.add_argument("root", nargs="?", help="Directory containing markdown files. Defaults to the current directory.")
    parser.add_argument("--workspace", type=Path, help="Initialize and manage a task workspace in this directory.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host.")
    parser.add_argument("--port", type=int, default=8000, help="Bind port.")
    parser.add_argument("--edit-todo", action="store_true", help="Enable local browser edits to TODO.md in the root.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.workspace is not None and args.root is not None:
        parser.error("Use either a Markdown root or --workspace.")
    root = (args.workspace or Path(args.root or ".")).expanduser().resolve()
    edit_todo = args.edit_todo or args.workspace is not None
    if edit_todo and args.host != "127.0.0.1":
        parser.error("Task workspaces require --host 127.0.0.1")
    if args.workspace is not None:
        try:
            root.mkdir(parents=True, exist_ok=True)
            todo = root / "TODO.md"
            if read_local(todo) is None:
                save_markdown(todo, None, b"# To-do\n")
        except (OSError, TaskError) as error:
            parser.error(f"Could not initialize the task workspace: {error}")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(root, edit_todo=edit_todo))
    host, port = server.server_address[:2]
    print(f"Serving {root} on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 130
    return 0
