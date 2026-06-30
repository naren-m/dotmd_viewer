# Dotmd Viewer Implementation Plan

**For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans implement plan task-by-task. Steps use checkbox (`- [ ]`) syntax tracking.

**Goal:** Build `dotmd-viewer`, a tiny CLI that serves markdown files from a chosen root over HTTP.

**Architecture:** Keep server code in one module using `ThreadingHTTPServer`. Resolve all requested paths under the configured root before reading. Render markdown with escaped raw HTML and rewrite local markdown links to `/view/...`.

**Tech Stack:** Python 3.11+, stdlib HTTP server, `markdown`, `pygments`, `pytest`.

---

### Task 1: Package and CLI (`dotmd-1nz`)

**Files:**
- Create: `dotmd_viewer/__init__.py`
- Create: `dotmd_viewer/__main__.py`
- Create: `pyproject.toml`

- [x] **Step 1: Add package entry points**

Create `dotmd_viewer/__main__.py`:

```python
from .server import main

if __name__ == "__main__":
    raise SystemExit(main())
```

Create `dotmd_viewer/__init__.py`:

```python
__version__ = "0.1.0"
```

- [x] **Step 2: Add project metadata**

Create `pyproject.toml` with `markdown`, `pygments`, pytest config, and console script:

```toml
[project]
name = "dotmd-viewer"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["markdown>=3.6", "pygments>=2.18"]

[project.scripts]
dotmd-viewer = "dotmd_viewer.server:main"

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [x] **Step 3: Verify import failure until server exists**

Run: `python -m dotmd_viewer --help`

Expected: fails with `No module named 'dotmd_viewer.server'`.

### Task 2: HTTP Server (`dotmd-x26`)

**Files:**
- Create: `dotmd_viewer/server.py`

- [x] **Step 1: Implement server routes**

Create `dotmd_viewer/server.py` with:

- `main(argv=None)` parses `[root]`, `--host`, `--port`.
- `/healthz` returns `ok`.
- `/` lists sorted `.md` and `.markdown` files.
- `/view/<relative.md>` renders escaped markdown.
- `/raw/<relative.md>` serves original markdown.
- unsafe paths and non-markdown paths return 404.

- [x] **Step 2: Verify CLI help**

Run: `python -m dotmd_viewer --help`

Expected: exits 0 and shows `root`, `--host`, `--port`.

### Task 3: Tests and Verification (`dotmd-zap`)

**Files:**
- Create: `tests/test_server.py`

- [x] **Step 1: Add route tests**

Create pytest tests for:

- index includes nested markdown files.
- `/view/...` renders headings, tables, code highlighting.
- raw HTML stays escaped.
- `../` traversal returns 404.
- relative markdown links rewrite to `/view/...`.
- `/raw/...` returns `text/markdown`.

- [x] **Step 2: Run tests**

Run: `python -m pytest`

Expected: all tests pass.

- [x] **Step 3: Manual smoke**

Run: `python -m dotmd_viewer . --host 127.0.0.1 --port 0` in a short harness.

Expected: server starts and reports chosen root and address.
