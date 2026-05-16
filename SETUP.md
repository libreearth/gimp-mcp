# GIMP-MCP Setup (GIMP 3.x)

> The historical `README.md` describes a GIMP 2.10 workflow and references
> files that do not exist in this repo. **This document supersedes it for
> GIMP 3.x**, which is what the code actually targets
> (`gi.require_version('Gimp', '3.0')`).

## What this is

Two cooperating pieces:

| File | Role | Runs where |
|---|---|---|
| `gimp_mcp_server.py` | GIMP **plug-in**. Opens a TCP socket bridge on `localhost:9876` and executes commands against the GIMP 3 API. | Inside GIMP (GIMP's bundled Python) |
| `gimp_mcp_client.py` | The **MCP server** an AI client (Claude, etc.) talks to over stdio. It is a socket *client* to the plug-in. | Outside GIMP (any Python ≥ 3.10 with `mcp`) |

Data flow: `AI client → (stdio/MCP) → gimp_mcp_client.py → (TCP 9876) → gimp_mcp_server.py → GIMP`.

## Requirements

- **GIMP 3.0 or newer** (developed/tested on GIMP 3.2.4). *Not* GIMP 2.10.
- Python ≥ 3.10 for the MCP server side (the `mcp` package requires it). GIMP
  supplies its own Python for the plug-in side.

## 1. Install the GIMP plug-in

GIMP 3 requires a plug-in to live in **its own subdirectory** named after the
script, and to be **executable**.

```bash
# Locate your GIMP 3 plug-ins dir (version segment matches your GIMP):
#   Linux:   ~/.config/GIMP/3.0/plug-ins/
#   macOS:   ~/Library/Application Support/GIMP/3.0/plug-ins/   (3.2 → .../GIMP/3.2/)
#   Windows: %APPDATA%\GIMP\3.0\plug-ins\
PLUGDIR="$HOME/.config/GIMP/3.0/plug-ins/gimp_mcp_server"
mkdir -p "$PLUGDIR"
cp gimp_mcp_server.py "$PLUGDIR/"
chmod +x "$PLUGDIR/gimp_mcp_server.py"
```

If GIMP does not load the plug-in, point its shebang at GIMP's bundled Python
(the system `python3` usually lacks the `Gimp` GObject bindings). Example macOS:
`#!/Applications/GIMP.app/Contents/MacOS/python3`.

Restart GIMP. The plug-in appears under **`Filters → Development → Start MCP
Server`**. The menu item is greyed out until an image is open (it is registered
as an `ImageProcedure`).

## 2. Run the MCP server

With [`uv`](https://docs.astral.sh/uv/) (recommended — no virtualenv to manage):

```bash
uv run --no-project --python 3.11 --with mcp python gimp_mcp_client.py
```

To register it with Claude Code:

```bash
claude mcp add gimp-mcp -- uv run --no-project --python 3.11 --with mcp \
  python /absolute/path/to/gimp_mcp_client.py
```

## 3. Start it (every GIMP session)

1. Open GIMP, open or create an image.
2. `Filters → Development → Start MCP Server`. **This menu action intentionally
   does not return** — the plug-in process must stay alive to serve the socket.
   GIMP stays usable; do not click it twice (the port can only bind once).
3. Use the MCP tools from your AI client. The client auto-reconnects, so the
   first call after (re)starting the plug-in just works.

Repeat step 2 each time you launch GIMP — the bridge is per-session.

## Tools

- `call_api(api_path, args, kwargs)` — call any GIMP 3 API; a leading `Gimp.`
  is optional (`Gimp.version`, `get_images`). Works for namespace-level
  functions, not instance methods needing a live object.
- `list_images()` → `[{id, name}, ...]`
- `get_image_info(image_id)` → `{id, name, width, height, layers:[...]}`
- `apply_gaussian_blur(image_id, radius)` — applies the GEGL
  `gegl:gaussian-blur` filter; `radius` maps to GEGL std-dev (px).

## Troubleshooting

- **"Start MCP Server" greyed out** → no image open (it's an `ImageProcedure`).
- **Tools error with "Could not talk to GIMP"** → the plug-in isn't running;
  re-do step 3. Confirm with `lsof -nP -iTCP:9876 -sTCP:LISTEN`.
- **Plug-in doesn't appear in the menu** → check it is in its own subdir,
  executable, and the shebang resolves to a Python with GIMP bindings.
