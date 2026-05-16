#!/usr/bin/env python3
# GIMP MCP Server Plugin  (hardened fork of libreearth/gimp-mcp)
# Runs INSIDE GIMP 3.x. Starts a socket bridge so an external MCP server
# (gimp_mcp_client.py) can drive GIMP.

import gi
gi.require_version('Gimp', '3.0')
from gi.repository import Gimp
gi.require_version('GimpUi', '3.0')
from gi.repository import GimpUi
from gi.repository import GLib
from gi.repository import Gio
import socket
import threading
import json
import sys
import traceback


def N_(message): return message
def _(message): return GLib.dgettext(None, message)


def serialize(obj):
    """Recursively convert GIMP/Python objects into JSON-friendly values.

    GIMP 3.0 objects expose .get_id()/.get_name(); the GIMP 2.10-era .ID
    attribute the original code looked for does not exist in GIMP 3, which is
    why results used to come back as "<Gimp.Image object at 0x...>".
    """
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [serialize(x) for x in obj]
    get_id = getattr(obj, "get_id", None)
    if callable(get_id):
        info = {"id": get_id(), "type": obj.__class__.__name__}
        get_name = getattr(obj, "get_name", None)
        if callable(get_name):
            try:
                info["name"] = get_name()
            except Exception:
                pass
        return info
    if hasattr(obj, "ID"):  # legacy GIMP 2.x fallback
        return {"id": obj.ID, "type": obj.__class__.__name__}
    return str(obj)


class MCPPlugin(Gimp.PlugIn):
    def do_query_procedures(self):
        return ["plug-in-mcp-server"]

    def do_create_procedure(self, name):
        procedure = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run, None)
        procedure.set_menu_label(_("Start MCP Server"))
        procedure.set_documentation(_("Starts an MCP server to control GIMP externally"),
                                    _("Starts an MCP server to control GIMP externally"),
                                    name)
        procedure.set_attribution("gimp-mcp", "gimp-mcp", "2023")
        procedure.add_menu_path('<Image>/Filters/Development/')
        return procedure

    def run(self, procedure, run_mode, image, drawables, config, run_data):
        server_thread = threading.Thread(target=self.start_server, daemon=True)
        server_thread.start()
        print("MCP Server started on localhost:9876")
        # GIMP 3 destroys the plug-in process the instant run() returns, which
        # would kill the daemon server thread. Block on a GLib main loop: it
        # keeps the process alive AND gives GLib.idle_add() a loop to dispatch
        # commands on. Loop ends only when GIMP quits / the plug-in is killed.
        self.main_loop = GLib.MainLoop()
        try:
            self.main_loop.run()
        except KeyboardInterrupt:
            pass
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

    def start_server(self):
        host = 'localhost'
        port = 9876
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(1)
        print(f"Server listening on {host}:{port}")
        while True:
            try:
                client, addr = sock.accept()
                print(f"Connected to {addr}")
                threading.Thread(target=self.handle_client, args=(client,), daemon=True).start()
            except Exception as e:
                print(f"Server error: {e}")
                break
        sock.close()

    def handle_client(self, client):
        """Read newline-delimited JSON (NDJSON) commands.

        The original single recv(1024) + json.loads(whole buffer) truncated any
        message > 1 KB and could not frame multiple commands. We now split on
        '\\n', dispatch each complete line, and keep partial tails buffered.
        """
        buffer = b''
        while True:
            try:
                data = client.recv(4096)
                if not data:
                    break
                buffer += data
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        command = json.loads(line.decode('utf-8'))
                    except json.JSONDecodeError as e:
                        err = {"status": "error", "message": f"Invalid JSON: {e}"}
                        client.sendall((json.dumps(err) + "\n").encode('utf-8'))
                        continue
                    GLib.idle_add(self.execute_command, command, client)
            except Exception as e:
                print(f"Client error: {e}")
                break
        client.close()

    def execute_command(self, command, client):
        """Execute one command on GIMP's main thread (via GLib idle)."""
        cmd_type = command.get("type")
        params = command.get("params", {}) or {}
        try:
            if cmd_type == "call_api":
                result = self._call_api(params)
            elif cmd_type == "list_images":
                result = self._list_images()
            elif cmd_type == "get_image_info":
                result = self._get_image_info(params)
            elif cmd_type == "apply_gaussian_blur":
                result = self._apply_gaussian_blur(params)
            else:
                response = {"status": "error", "message": f"Unknown command: {cmd_type}"}
                client.sendall((json.dumps(response) + "\n").encode('utf-8'))
                return False
            response = {"status": "success", "result": serialize(result)}
        except Exception as e:
            response = {"status": "error", "message": str(e),
                        "traceback": traceback.format_exc()}
        try:
            client.sendall((json.dumps(response) + "\n").encode('utf-8'))
        except Exception as e:
            print(f"Failed to send response: {e}")
        return False  # one-shot idle callback

    # ---- command implementations -------------------------------------

    def _call_api(self, params):
        api_path = params["api_path"]
        args = params.get("args", [])
        kwargs = params.get("kwargs", {})
        parts = api_path.split(".")
        if parts and parts[0] == "Gimp":
            parts = parts[1:]
        target = Gimp
        for part in parts:
            target = getattr(target, part)
        return target(*args, **kwargs)

    def _list_images(self):
        return [{"id": img.get_id(), "name": img.get_name()}
                for img in Gimp.get_images()]

    def _get_image_info(self, params):
        image_id = params["image_id"]
        img = Gimp.Image.get_by_id(image_id)
        if img is None:
            raise ValueError(f"No image with id {image_id}")
        return {
            "id": img.get_id(),
            "name": img.get_name(),
            "width": img.get_width(),
            "height": img.get_height(),
            "layers": [{"id": l.get_id(), "name": l.get_name()}
                       for l in img.get_layers()],
        }

    def _apply_gaussian_blur(self, params):
        image_id = params["image_id"]
        std_dev = float(params.get("radius", 5.0))
        img = Gimp.Image.get_by_id(image_id)
        if img is None:
            raise ValueError(f"No image with id {image_id}")
        drawables = img.get_selected_drawables()
        if not drawables:
            layers = img.get_layers()
            if not layers:
                raise ValueError("Image has no drawable/layer to blur")
            drawables = [layers[0]]
        drawable = drawables[0]
        # GIMP 3.x removed the legacy 'plug-in-gauss' PDB procedure. Blur is now
        # a GEGL operation applied through the DrawableFilter API.
        cfg = None
        try:
            fltr = Gimp.DrawableFilter.new(drawable, "gegl:gaussian-blur",
                                           "Gaussian Blur")
            cfg = fltr.get_config()
            cfg.set_property("std-dev-x", std_dev)
            cfg.set_property("std-dev-y", std_dev)
            fltr.update()
            drawable.merge_filter(fltr)
            Gimp.displays_flush()
        except Exception as e:
            # Self-diagnosing: report the live API so any wrong name can be
            # corrected in one more cycle instead of blind guessing.
            diag = {"error": str(e)}
            try:
                diag["drawable_filter_methods"] = [
                    m for m in dir(Gimp.Drawable) if "filter" in m.lower()]
            except Exception:
                pass
            try:
                if cfg is not None:
                    diag["config_props"] = [
                        p.name for p in cfg.list_properties()]
            except Exception:
                pass
            raise RuntimeError(f"Gaussian blur failed: {json.dumps(diag)}")
        return {"status": "blurred", "image_id": image_id,
                "std_dev": std_dev, "drawable_id": drawable.get_id()}


Gimp.main(MCPPlugin.__gtype__, sys.argv)
