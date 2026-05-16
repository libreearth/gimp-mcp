#!/usr/bin/env python3
# GIMP MCP Server Script  (hardened fork of libreearth/gimp-mcp)
# This is the MCP server Claude talks to over stdio; it is a socket *client*
# to the gimp_mcp_server.py plug-in running inside GIMP on localhost:9876.

from mcp.server.fastmcp import FastMCP, Context
import socket
import json
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("GimpMCPServer")


class GimpConnection:
    """Newline-delimited-JSON socket client to the in-GIMP bridge."""

    def __init__(self, host='localhost', port=9876):
        self.host = host
        self.port = port
        self.sock = None
        self._buf = b''

    def connect(self):
        self.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(15)
        s.connect((self.host, self.port))
        self.sock = s
        self._buf = b''
        logger.info(f"Connected to GIMP at {self.host}:{self.port}")

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self._buf = b''

    def _recv_line(self):
        while b'\n' not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("GIMP closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b'\n', 1)
        return line

    def _roundtrip(self, command):
        self.sock.sendall((json.dumps(command) + "\n").encode('utf-8'))
        return json.loads(self._recv_line().decode('utf-8'))

    def send_command(self, command_type, params=None):
        command = {"type": command_type, "params": params or {}}
        # One transparent reconnect+retry: if the GIMP plug-in was restarted
        # the cached socket is dead, so the first attempt fails; we drop it and
        # reconnect once. This removes the original global-cache design's
        # "fails 2-3 times before it heals" behaviour.
        last_err = None
        for attempt in (1, 2):
            try:
                if self.sock is None:
                    self.connect()
                return self._roundtrip(command)
            except Exception as e:
                last_err = e
                logger.error(f"Communication error (attempt {attempt}): {e}")
                self.close()
        raise Exception(
            "Could not talk to GIMP. Ensure GIMP is running and "
            f"'Filters > Development > Start MCP Server' is active. ({last_err})")


_gimp_connection = None


def get_gimp_connection():
    global _gimp_connection
    if _gimp_connection is None:
        _gimp_connection = GimpConnection()
    return _gimp_connection


mcp = FastMCP("GimpMCP", instructions="GIMP integration through MCP")


def _run(command_type, params=None):
    try:
        result = get_gimp_connection().send_command(command_type, params)
    except Exception as e:
        return f"Error: {e}"
    if result.get("status") == "success":
        return json.dumps(result["result"])
    return f"Error: {result.get('message')}"


@mcp.tool()
def call_api(ctx: Context, api_path: str, args: list = [], kwargs: dict = {}) -> str:
    """Call any GIMP 3.0 API method dynamically.

    api_path resolves from the Gimp namespace; a leading "Gimp." is optional
    (e.g. "Gimp.version", "version", "Gimp.get_images"). This resolves
    attributes then calls the final one, so it works for namespace-level
    functions but NOT for instance methods needing a live object. Use the
    dedicated tools below for image/layer operations.
    """
    return _run("call_api", {"api_path": api_path, "args": args, "kwargs": kwargs})


@mcp.tool()
def list_images(ctx: Context) -> str:
    """List all open images in GIMP. Returns JSON: [{id, name}, ...]."""
    return _run("list_images")


@mcp.tool()
def get_image_info(ctx: Context, image_id: int) -> str:
    """Get id/name/width/height/layers for an image. Returns JSON."""
    return _run("get_image_info", {"image_id": image_id})


@mcp.tool()
def apply_gaussian_blur(ctx: Context, image_id: int, radius: float = 5.0) -> str:
    """Apply a Gaussian blur to the image's selected (or first) drawable."""
    return _run("apply_gaussian_blur", {"image_id": image_id, "radius": radius})


def main():
    mcp.run()


if __name__ == "__main__":
    main()
