from __future__ import annotations

import http.client
import html
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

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
