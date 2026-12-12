from __future__ import annotations

import http.client
import html
import threading
from collections.abc import Iterator
from hashlib import sha256
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

import pytest

from dotmd_viewer.server import make_handler


@pytest.fixture
def markdown_root(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir()
    (tmp_path / "README.md").write_text("# Home\n\n[Guide](docs/guide.md)\n", encoding="utf-8")
    (tmp_path / "error.md").write_text('{&quot;error&quot;:&quot;Cluster not found&quot;}\n', encoding="utf-8")
    (tmp_path / "inline-json.md").write_text('Thin body: `{"error":"Cluster not found"}`\n', encoding="utf-8")
    (tmp_path / "notes.markdown").write_text("# Notes\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("# Not markdown\n", encoding="utf-8")
    (tmp_path / "diagram.md").write_text(
        "# Flow\n\n"
        "```mermaid\n"
        "graph TD\n"
        "  A-->B\n"
        "```\n\n"
        "```python\n"
        "print('hi')\n"
        "```\n\n"
        "```mermaid\n"
        "graph LR\n"
        "  X[<img src=x onerror=alert(1)>]-->Y\n"
        "```\n",
        encoding="utf-8",
    )
    (docs / "guide.md").write_text(
        "# Guide\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\n```python\nprint('hi')\n```\n\n<script>alert(1)</script>\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture
def server(markdown_root: Path) -> Iterator[tuple[str, int]]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(markdown_root))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv.server_address[:2]
    srv.shutdown()
    thread.join(timeout=5)


def get(server: tuple[str, int], path: str) -> tuple[int, str, str]:
    conn = http.client.HTTPConnection(*server, timeout=5)
    conn.request("GET", path)
    response = conn.getresponse()
    body = response.read().decode("utf-8", "replace")
    conn.close()
    return response.status, response.getheader("content-type", ""), body


def test_index_includes_nested_markdown(server: tuple[str, int]) -> None:
    status, content_type, body = get(server, "/")
    assert status == 200
    assert content_type.startswith("text/html")
    assert "README.md" in body
    assert "docs/guide.md" in body
    assert "notes.markdown" in body


def test_view_renders_markdown_and_escapes_html(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/docs/guide.md")
    assert status == 200
    assert "<h1" in body and "Guide" in body
    assert "<table>" in body
    assert "codehilite" in body
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_view_decodes_entities_once(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/error.md")

    assert status == 200
    assert '{"error":"Cluster not found"}' in html.unescape(body)
    assert "&amp;quot;" not in body


def test_view_keeps_inline_json_quotes_readable(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/inline-json.md")

    assert status == 200
    assert '{"error":"Cluster not found"}' in html.unescape(body)
    assert "&amp;quot;" not in body


def test_view_renders_mermaid_diagrams(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/diagram.md")

    assert status == 200
    assert body.count('<pre class="mermaid">') == 2
    assert "graph TD" in body
    assert "A--&gt;B" in body
    assert "codehilite" in body
    assert 'securityLevel: "strict"' in body
    assert "mermaid.esm.min.mjs" in body
    assert "<img" not in body
    assert "&lt;img src=x onerror=alert(1)&gt;" in body
    assert "&amp;lt;img" not in body


def test_view_has_copy_markdown_button(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/docs/guide.md")
    assert status == 200
    assert 'data-copy-source="/raw/docs/guide.md"' in body
    assert "Copy markdown" in body
    assert "navigator.clipboard.writeText" in body


def test_traversal_returns_404(server: tuple[str, int]) -> None:
    status, _, _ = get(server, "/view/../AGENTS.md")
    assert status == 404


def test_non_markdown_returns_404(server: tuple[str, int]) -> None:
    status, _, _ = get(server, "/view/notes.txt")
    assert status == 404


def test_relative_markdown_links_rewrite_to_view(server: tuple[str, int]) -> None:
    status, _, body = get(server, "/view/README.md")
    assert status == 200
    assert 'href="/view/docs/guide.md"' in body


def test_raw_returns_markdown(server: tuple[str, int]) -> None:
    status, content_type, body = get(server, "/raw/docs/guide.md")
    assert status == 200
    assert content_type.startswith("text/markdown")
    assert "# Guide" in body


def test_view_follows_in_root_symlink(server: tuple[str, int], markdown_root: Path) -> None:
    outside = markdown_root.parent / "outside.md"
    outside.write_text("# Outside\n\nlinked-body\n", encoding="utf-8")
    (markdown_root / "linked.md").symlink_to(outside)

    status, _, body = get(server, "/view/linked.md")
    assert status == 200
    assert "linked-body" in body
    raw_status, _, raw = get(server, "/raw/linked.md")
    assert raw_status == 200
    assert "linked-body" in raw
    _, _, index = get(server, "/")
    assert "linked.md" in index

    outside.unlink()
    status, _, body = get(server, "/view/linked.md")
    assert status == 404
    assert "linked-body" not in body
    _, _, index = get(server, "/")
    assert "linked.md" not in index


def test_symlink_directory_outside_root_returns_404(server: tuple[str, int], markdown_root: Path) -> None:
    secret = markdown_root.parent / "secret"
    secret.mkdir()
    (secret / "hidden.md").write_text("secret-body\n", encoding="utf-8")
    (markdown_root / "escape").symlink_to(secret)

    status, _, body = get(server, "/view/escape/hidden.md")
    assert status == 404
    assert "secret-body" not in body
def test_todo_edit_save_and_agent_update(markdown_root: Path) -> None:
    todo = markdown_root / "TODO.md"
    source = "## Project A\n\n- [ ] Task — [Agent](codex://threads/example)\n"
    todo.write_text(source)
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(markdown_root, edit_todo=True)) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        address = srv.server_address[:2]
        path = "/view/TODO.md"
        origin = f"http://127.0.0.1:{address[1]}"
        conn = http.client.HTTPConnection(*address, timeout=5)
        fields = {"version": sha256(source.encode()).hexdigest(), "markdown": source.replace("[ ]", "[x]")}
        headers = {"Origin": origin, "Content-Type": "application/x-www-form-urlencoded"}
        try:
            _, _, body = get(address, path)
            assert 'href="codex://threads/example"' in body
            assert 'type="checkbox" disabled>' in body
            _, _, body = get(address, path + "?edit")
            assert fields["version"] in body
            assert html.escape(source) in body

            conn.request("POST", path, urlencode(fields), headers)
            response = conn.getresponse()
            assert response.status == 303
            assert response.getheader("Location") == path
            response.read()
            assert todo.read_text() == fields["markdown"]

            fields["version"] = sha256(todo.read_bytes()).hexdigest()
            todo.write_text("## Project B\n\n- [ ] Agent update\n")
            conn.request("POST", path, urlencode(fields), headers)
            response = conn.getresponse()
            assert response.status == 409
            assert "Unsaved draft" in response.read().decode()
            assert "Agent update" in get(address, path)[2]

            conn.request("POST", path, urlencode(fields), {**headers, "Origin": "https://example.com"})
            response = conn.getresponse()
            assert response.status == 403
            response.read()
            conn.request("POST", "/view/README.md", urlencode(fields), headers)
            response = conn.getresponse()
            assert response.status == 404
            response.read()
        finally:
            conn.close()
            srv.shutdown()
            thread.join(timeout=5)


@pytest.mark.parametrize("new_chat", [
    "codex://threads/22222222-2222-4222-8222-222222222222",
    "cursor-session:22222222-2222-4222-8222-222222222222",
])
def test_task_api_keeps_one_id_across_chats(markdown_root: Path, new_chat: str) -> None:
    import json

    todo = markdown_root / "TODO.md"
    todo.write_text("# To-do\n\n## Other work\n\n- [ ] Keep this task\n")
    first_chat = "codex://threads/11111111-1111-4111-8111-111111111111"
    data = {"project": "Journal viewer", "workspace": "work", "root": "viewer", "date": "2026-12-11",
            "title": "Verify import", "chat": first_chat}
    headers = {"Content-Type": "application/json"}
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(markdown_root, edit_todo=True)) as srv:
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        conn = http.client.HTTPConnection(*srv.server_address[:2], timeout=5)

        def post(path: str, body: dict, request_headers: dict = headers) -> tuple[int, dict]:
            conn.request("POST", path, json.dumps(body), request_headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())

        try:
            assert post("/todos", data, {**headers, "Origin": "https://other.example"})[0] == 403
            status, created = post("/todos", data)
            assert status == 201 and created["status"] == "In progress"
            assert post("/todos", data) == (200, created)
            task_id = created["id"]
            note = markdown_root / f"projects/journal-viewer/notes/{task_id}.md"
            assert created["note"] == note.relative_to(markdown_root).as_posix()
            assert "**State:** In progress" in note.read_text()
            assert "[To-do](../../TODO.md#journal-viewer)" in (note.parent.parent / "README.md").read_text()
            record = "## Scratch notes\n\n- Keep this note.\n\n## Reports\n\n- Keep this report.\n"
            note_url = f"/notes/{created['note']}"
            first = json.loads(get(srv.server_address[:2], note_url)[2])
            other = json.loads(get(srv.server_address[:2], note_url)[2])
            first["markdown"] = first["markdown"].replace("## Scratch notes\n\n## Reports\n", record)
            assert post(note_url, first)[0] == 200
            assert post(note_url, other)[0] == 409
            assert json.loads(get(srv.server_address[:2], f"/todos/{task_id}")[2])["note"] == created["note"]
            assert json.loads(get(srv.server_address[:2], "/todos")[2])["tasks"][0]["id"] == task_id
            path = f"/todos/{task_id}/update"
            status, current = post(path, {"action": "update", "chat": first_chat, "summary": "Found two journal folders"})
            assert status == 200 and current == created
            assert "**Latest:** Found two journal folders" in note.read_text()
            assert post(path, {"action": "handoff", "chat": "cursor-session:invalid id", "summary": "Invalid"})[0] == 400
            assert first_chat in todo.read_text()
            status, moved = post(path, {"action": "handoff", "chat": new_chat, "summary": "Try another folder"})
            assert status == 200 and moved == {**created, "chat": new_chat}
            assert new_chat in note.read_text() and record in note.read_text()
            finish = {"action": "finish_work", "chat": first_chat, "summary": "Verified both folders"}
            assert post(path, finish)[0] == 409
            assert post(path, {**finish, "chat": new_chat}) == (200, {**moved, "status": "Done"})
            source = todo.read_text()
            assert source.count(f"**{task_id}**") == 1 and "Keep this task" in source
            assert f"]({created['note']})" in source
            assert "[Project notes](projects/journal-viewer/README.md)" in source
            report = note.read_text()
            assert record in report and new_chat in report and first_chat not in report
            assert "**State:** Done" in report and "Verified both folders" in report
            assert new_chat in source and first_chat not in source
            assert json.loads(get(srv.server_address[:2], f"/todos/{task_id}")[2])["chat"] == new_chat
            board = get(srv.server_address[:2], "/view/TODO.md")[2]
            if new_chat.startswith("cursor-session:"):
                assert f"<code>{new_chat}</code>" in board
            else:
                assert f'href="{new_chat}"' in board
            assert "Verified both folders" in source and "Try another folder" not in source
            assert f"### Done\n\n- [x] **{task_id}**" in source

            assert post("/projects", {"name": "Second Project"})[0] == 200
            projects = json.loads(get(srv.server_address[:2], "/projects")[2])["projects"]
            assert {"name": "Second Project", "note": "projects/second-project/README.md"} in projects
            report_url = "/notes/projects/second-project/notes/findings.md"
            assert post(report_url, {"version": None, "markdown": "# Findings\n"})[0] == 200
            assert json.loads(get(srv.server_address[:2], report_url)[2])["markdown"] == "# Findings\n"
            assert post("/notes/projects/second-project/notes/../README.md", {"version": None, "markdown": "change"})[0] == 404
        finally:
            conn.close()
            srv.shutdown()
            worker.join(timeout=5)
