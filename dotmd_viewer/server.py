from __future__ import annotations

import argparse
import html
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import markdown
from pygments.formatters import HtmlFormatter

MARKDOWN_SUFFIXES = {".md", ".markdown"}
MD_LINK_RE = re.compile(r"(\[[^\]]+\]\()([^)]+)(\))")
MERMAID_FENCE_RE = re.compile(r"```mermaid[ \t]*\r?\n(.*?)```", re.DOTALL)
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@12.1.0/dist/mermaid.esm.min.mjs"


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


def make_handler(root: Path) -> type[BaseHTTPRequestHandler]:
    root = root.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def send_bytes(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def not_found(self) -> None:
            self.send_bytes(HTTPStatus.NOT_FOUND, b"not found\n", "text/plain; charset=utf-8")

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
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
    parser.add_argument("root", nargs="?", default=".", help="Directory containing markdown files.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host.")
    parser.add_argument("--port", type=int, default=8000, help="Bind port.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(root))
    host, port = server.server_address[:2]
    print(f"Serving {root} on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 130
    return 0
