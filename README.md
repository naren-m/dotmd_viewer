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

Defaults:

```bash
dotmd-viewer . --host 127.0.0.1 --port 8000
```
