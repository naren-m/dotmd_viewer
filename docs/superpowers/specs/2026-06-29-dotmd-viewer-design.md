## TL;DR

- Build `dotmd-viewer`, a tiny CLI that serves markdown files from a chosen root directory over HTTP.
- Use stdlib `ThreadingHTTPServer` plus `python-markdown` and `pygments`, following the simple RIR server shape.
- Non-goals: archive dashboards, auth, search, live reload, config files, background daemon lifecycle.
- Main risk: path traversal and raw HTML injection; solve with resolved-path checks and pre-escaping raw HTML before markdown rendering.

## Flow

```mermaid
flowchart LR
  design[design] --> plan[plan]
  plan --> implement[implement]
  implement --> request_review[request_review]
  request_review --> pr_watch[pr-watch]
  pr_watch --> finishup[finishup]
```

## Sequence

```mermaid
sequenceDiagram
  participant User
  participant CLI
  participant Server
  participant FS as Markdown files
  User->>CLI: dotmd-viewer . --port 8000
  CLI->>Server: start ThreadingHTTPServer
  User->>Server: GET /
  Server->>FS: list **/*.md
  Server-->>User: HTML index
  User->>Server: GET /view/docs/a.md
  Server->>FS: resolve path inside root, read file
  Server-->>User: rendered HTML
```

## Components

```mermaid
flowchart TB
  CLI[argparse CLI] --> HTTP[ThreadingHTTPServer]
  HTTP --> Router[index/view/raw/healthz routes]
  Router --> SafePath[path resolver]
  Router --> Renderer[python-markdown extra/tables/fenced_code/codehilite]
  SafePath --> Files[(root/**/*.md)]
```

## Design

The CLI should feel like Python's simple HTTP server:

```bash
dotmd-viewer [root] --host 127.0.0.1 --port 8000
python -m dotmd_viewer [root] --host 127.0.0.1 --port 8000
```

Defaults:

- `root`: current working directory.
- `host`: `127.0.0.1`.
- `port`: `8000`.

Routes:

- `/` lists markdown files under root, sorted by relative path.
- `/view/<relative.md>` renders a markdown file as HTML.
- `/raw/<relative.md>` returns original markdown as `text/markdown`.
- `/healthz` returns plain `ok`.

Security and correctness:

- Resolve requested paths against root and reject anything outside root.
- Serve only files ending in `.md` or `.markdown`.
- Read files as UTF-8 with replacement for invalid bytes.
- Pre-escape raw HTML in markdown source, then render with `extra`, `tables`, `fenced_code`, `codehilite`, `sane_lists`, and `toc`.
- Rewrite relative local markdown links to `/view/...`; leave external, absolute, anchor, and non-markdown links alone.

UI:

- One inline CSS page template.
- Sticky top bar with index link, root path, and current file path.
- GitHub-like markdown typography, readable width, table and code styling.
- No JavaScript.

## Tests

Use the smallest checks that prove behavior:

- Index includes nested markdown files.
- `/view/...` renders headings/tables/code.
- Code fences get syntax-highlighted HTML/CSS.
- Raw HTML source stays inert text.
- `../` path traversal returns 404.
- Relative markdown links rewrite to `/view/...`.

## Implementation Notes

- Keep code in one package, likely `dotmd_viewer/__main__.py` and `dotmd_viewer/server.py`.
- Add `pyproject.toml` only for CLI entry point and dependency metadata.
- Use `markdown` and `pygments`; do not add FastAPI or uvicorn.
- Current workspace is not a git repo, so design commit is skipped unless repo is initialized or moved.
