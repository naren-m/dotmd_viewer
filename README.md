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

## Task board

Run `dotmd-viewer . --edit-todo` from the folder that contains `TODO.md` and open
[the task board](http://127.0.0.1:8000/view/TODO.md). Select **Edit**, update the
Markdown, and select **Save**. Editing is local to this computer.

Use `##` headings for projects and `- [ ]` or `- [x]` for tasks. Use **Copy chat
deep link** in Codex and paste the link beside the task. Multiple agents can
have links on the same task line. Keep the latest update there too.
To assign work, give the agent the full path to `TODO.md` and the task, then
ask it to update only that task. Reload the page to see file edits from agents.
If the browser reports a conflict, copy your draft and reopen the editor to
merge it with the latest file.

## Run tasks from an agent chat

Start the viewer with `--edit-todo`, then run these commands from the work
project. Use the returned ID in the next chat.

```bash
dotmd-task start_working_on "Verify journal import"
dotmd-task handoff T-7f3a --summary "Verify the second journal folder"
dotmd-task finish_work T-7f3a --summary "Both folders verified"
```

`dotmd-task` reads the Codex chat ID and uses the Git root for the project
and root folder. Its parent folder supplies the workspace name. To use a display
name by default, set `project` under `[tool.dotmd-task]` in `pyproject.toml`.
Set `DOTMD_TASK_URL` or pass `--url` for a viewer on a different local port.

`POST /todos` accepts JSON fields `project`, `workspace`, `root`, `date`,
`title`, and `chat`. A start with the same project, date, and title returns
its existing ID. `POST /todos/{id}/update` accepts `action`, `chat`, and
`summary`. Use `handoff` to change the active chat and `finish_work` from
that chat to move the task to **Done**. For Cursor, supply the actual session
ID with `--cursor-session-id` to the CLI, or send `cursor-session:<id>` as
`chat` in JSON. The board displays the Cursor session ID. Both routes write to the viewer's
`TODO.md`. Run the viewer on the host that stores the file and connect
through the SSH tunnel when running the CLI from another host.

Starting a task also creates `projects/<project>/notes/<task-id>.md` and links
it from `TODO.md`. The project's notes page links back to its to-dos. Use the
`note` path in the API response for scratch notes and reports. Handoff and
finish update the status and active chat in that same note.

## A workspace for several agents

Start with any directory on the host that stores the notes. The viewer creates
`TODO.md` if it is missing. Project pages and notes go under `projects/` in
that directory.

```bash
dotmd-viewer --workspace ~/notes/task-workspace --port 8767
```

| Request | What it does |
|---|---|
| `GET /projects` | Lists project names and project note paths. |
| `POST /projects` | Creates a project from `{"name":"Journal viewer"}`. Starting a task can also create the project. |
| `GET /todos` or `GET /todos/{id}` | Reads tracked tasks, their status, chat, and note paths. |
| `POST /todos` | Starts a task and creates its note. |
| `POST /todos/{id}/update` | Uses `action`, `chat`, and `summary` for `update`, `handoff`, or `finish_work`. |
| `GET /notes/{path}` | Returns the note's `markdown` and `version`. Use the relative note path from the project or task. |
| `POST /notes/{path}` | Saves `markdown` with the `version` from GET. Use `null` as the version to create a new Markdown note under an existing project's `notes/` folder. |

If a save returns HTTP `409`, GET the current note, merge your change, and
send the new version. On a remote host, use the existing SSH tunnel to reach
the viewer's loopback port.
