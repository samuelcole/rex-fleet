# SPDX-License-Identifier: Apache-2.0
"""One local socket per live Pi session. No terminal input or global install."""

import json
import shutil
import socket
import uuid
from pathlib import Path


def endpoint(state, sid):
    # Keep socket names short enough for macOS even with long fleet names.
    directory = state.parent.parent / "pi"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return str(directory / uuid.UUID(sid.removeprefix("pi_")).hex)


def request(state, sid, action, **params):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(5)
        client.connect(endpoint(state, sid))
        message = dict(fleet=state.name, sid=sid, action=action, **params)
        client.sendall(json.dumps(message).encode() + b"\n")
        with client.makefile("rb") as stream:
            reply = json.loads(stream.readline(65536))
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply["result"]


def launch(state, info, fleet, label, parent, cmd, prompt=None):
    sid = info["sid"]
    address = endpoint(state, sid)
    try:
        request(state, sid, "status")
    except (FileNotFoundError, ConnectionRefusedError):
        Path(address).unlink(missing_ok=True)
    else:
        raise SystemExit("Pi session already running")
    pi = shutil.which("pi")
    if not pi:
        raise SystemExit("Pi is not on PATH")
    # Pi's /reload re-reads .ts extensions, but Node caches .mjs until Pi restarts.
    extension = Path(__file__).with_name("pi-fleet.ts")
    ready = address + ".ready"
    # Launch holds this fleet's ownership lock, so no other launch is waiting.
    Path(ready).unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(ready)
        try:
            listener.listen(1)
            listener.settimeout(15)
            block = cmd(
                "rex",
                "window",
                "new",
                "-s",
                parent,
                label,
                "--focus=false",
                "-c",
                info["directory"],
                "--json",
                "--env",
                f"REX_FLEET={fleet}",
                "--env",
                f"REX_FLEET_ROLE={label.split(':', 1)[1].partition('@')[0]}",
                "--env",
                f"REX_FLEET_SOCKET={address}",
                "--env",
                f"REX_FLEET_PI_SESSION={sid}",
                "--env",
                "REX_FLEET_CLAUDE_SESSION=",
                "--",
                pi,
                "--extension",
                str(extension),
                "--session-dir",
                str(state / "sessions"),
                "--session-id",
                sid.removeprefix("pi_"),
                "--model",
                info["model"],
                "--name",
                label,
                *([prompt] if prompt else []),
            )["block_ids"][0]
            try:
                conn, _ = listener.accept()
                conn.close()
            except TimeoutError:
                print("Pi startup unconfirmed. Check the tab before sending mail.")
            return block
        finally:
            Path(ready).unlink(missing_ok=True)
