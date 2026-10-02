# dotmd-viewer

Tiny local markdown viewer.

## Install

From this folder:

```bash
uv tool install --force .
```

If you prefer pip, use a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
```

## Use

Serve markdown files from any folder:

```bash
dotmd-viewer /path/to/markdown/files --port 8000
```

Open:

```text
http://127.0.0.1:8000/
```

Fenced `mermaid` blocks render as diagrams in the browser. The page loads Mermaid 12.1.0 from jsDelivr and runs it with `securityLevel: "strict"`.

Defaults:

```bash
dotmd-viewer . --host 127.0.0.1 --port 8000
```
