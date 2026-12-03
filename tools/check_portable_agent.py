"""Verify the shipped Agent without starting a game task or writing user data."""

import json
import os
from pathlib import Path
import subprocess
import sys


def check_agent(root, scratch):
    if not all(Path(entry).resolve().is_relative_to(root) for entry in sys.path):
        raise RuntimeError("Portable Python is loading packages from outside the installation")
    os.environ["MAAFW_BINARY_PATH"] = str(root / "maafw")

    import cv2  # Load the DLL-dependent OpenCV bindings as part of the check.
    from maa.agent_client import AgentClient
    from maa.resource import Resource
    from maa.toolkit import Toolkit

    interface = json.loads((root / "interface.json").read_text(encoding="utf-8"))
    agent = interface["agent"]
    resource_path = root / "resource"
    for name in ("det.onnx", "rec.onnx", "keys.txt"):
        if not (resource_path / "model" / "ocr" / name).stat().st_size:
            raise RuntimeError(f"Missing OCR model data: {name}")

    os.chdir(scratch)
    if not Toolkit.init_option(scratch):
        raise RuntimeError("Could not initialize the packaged MaaFramework")
    resource = Resource()
    if not resource.post_bundle(resource_path).wait().succeeded:
        raise RuntimeError("Could not load the packaged resources")
    client = AgentClient()
    if not client.bind(resource) or not client.set_timeout(20000):
        raise RuntimeError("Could not initialize the packaged Agent client")

    env = {**os.environ, "MAAUTODORI_AGENT_CHECK_DIR": str(scratch), "MAAUTODORI_DEBUG_LOGS": "0"}
    executable = root / agent["child_exec"]
    with subprocess.Popen(
        [str(executable), "-B", *agent["child_args"], client.identifier],
        cwd=root,
        env=env,
    ) as process:
        try:
            if not client.connect() or not client.alive:
                raise RuntimeError("Packaged Agent failed to connect")
            if "Play" not in client.custom_action_list or "SongRecognition" not in client.custom_recognition_list:
                raise RuntimeError("Packaged Agent did not register the expected custom tasks")
        finally:
            if client.connected:
                client.disconnect()
            if process.poll() is None:
                process.terminate()
    print("Packaged Python, resources and Agent handshake passed.")


if __name__ == "__main__":
    if "--supervised" in sys.argv[2:] and sys.stdin.buffer.read(1) != b"1":
        raise SystemExit("Update supervisor did not start the Agent check")
    check_agent(Path(__file__).resolve().parents[1], Path(sys.argv[1]).resolve(strict=True))
