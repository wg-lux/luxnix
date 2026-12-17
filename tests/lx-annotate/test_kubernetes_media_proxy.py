"""Opt-in real Nginx delivery tests; only synthetic bytes and loopback listeners."""

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2] / "kubernetes/lx-annotate"
pytestmark = pytest.mark.skipif(
    os.environ.get("LX_RUN_CONTAINER_TESTS") != "1",
    reason="Set LX_RUN_CONTAINER_TESTS=1 to run the pinned image with rootless Podman",
)


def request(port, path, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


@pytest.fixture(scope="module")
def proxy(tmp_path_factory):
    # The Devenv Python wrapper injects libraries from a different nixpkgs
    # generation; system Podman/conmon must use their own linked libraries.
    podman_environment = {key: value for key, value in os.environ.items()
                          if key != "LD_LIBRARY_PATH"}
    class Application(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Cookie") != "session=synthetic-test":
                self.send_response(403)
            else:
                self.send_response(200)
                self.send_header(
                    "X-Accel-Redirect",
                    "/protected_media/escape.mp4" if self.path == "/escape" else
                    "/protected_media/clip.mp4",
                )
            self.end_headers()

        def log_message(self, *args):
            pass

    backend = ThreadingHTTPServer(("127.0.0.1", 0), Application)
    thread = threading.Thread(target=backend.serve_forever, daemon=True)
    thread.start()
    directory = tmp_path_factory.mktemp("media-proxy")
    data = directory / "data"
    static = directory / "static"
    (data / "storage").mkdir(parents=True)
    (static / ".vite").mkdir(parents=True)
    (data / "storage/clip.mp4").write_bytes(b"0123456789")
    (data / "outside.mp4").write_bytes(b"must not be served")
    (data / "storage/escape.mp4").symlink_to("../outside.mp4")
    (static / ".vite/manifest.json").write_text('{"test":true}')
    (static / "main.js").write_text("/* synthetic asset */")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    proxy_config = yaml.safe_load((ROOT / "media-proxy.yml").read_text())
    config = proxy_config["data"]["nginx.conf"]
    # Only ephemeral listener ports differ from the shipped configuration.
    config = config.replace("listen 8080;", f"listen 127.0.0.1:{port};")
    config = config.replace("127.0.0.1:8117", f"127.0.0.1:{backend.server_port}")
    config_file = directory / "nginx.conf"
    config_file.write_text(config)
    containers = yaml.safe_load((ROOT / "web-deployment.yaml").read_text())[
        "spec"
    ]["template"]["spec"]["containers"]
    image = next(item["image"] for item in containers if item["name"] == "media-proxy")
    container = None
    try:
        container = subprocess.check_output([
            "podman", "run", "--detach", "--pull=never",
            "--network=host", "--user=101:101", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=16m",
            "-v", f"{config_file}:/etc/nginx/nginx.conf:ro",
            "-v", f"{data}:/var/lib/lx-annotate/data:ro",
            "-v", f"{static}:/var/lib/lx-annotate/staticfiles:ro",
            "--entrypoint=nginx", image, "-g", "daemon off;",
        ], text=True, env=podman_environment).strip()
        for _ in range(50):
            try:
                if request(port, "/static/main.js")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            logs = subprocess.check_output(["podman", "logs", container], text=True,
                                           env=podman_environment)
            pytest.fail(f"Synthetic proxy did not start: {logs}")
        yield port
    finally:
        if container:
            subprocess.run(["podman", "rm", "--force", container], check=True,
                           stdout=subprocess.DEVNULL, env=podman_environment)
        backend.shutdown()
        backend.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize("path", [
    "/media/clip.mp4", "/protected_media/clip.mp4",
    "/api/media/hub/transfers/", "/endoreg-api/media/hub/transfers/",
])
def test_direct_media_and_machine_receiver_are_denied(proxy, path):
    assert request(proxy, path, {"X-Client-Cert-Verified": "SUCCESS"})[0] == 404


def test_application_denial_is_preserved(proxy):
    assert request(proxy, "/endoreg-api/media/videos/1/stream/")[0] == 403


def test_authorized_internal_redirect_supports_seeking(proxy):
    status, headers, body = request(proxy, "/endoreg-api/media/videos/1/stream/", {
        "Cookie": "session=synthetic-test", "Range": "bytes=2-5",
    })
    assert status == 206
    assert body == b"2345"
    assert headers["Content-Range"] == "bytes 2-5/10"
    assert "no-store" in headers["Cache-Control"]
    assert "X-Accel-Redirect" not in headers


def test_manifest_and_static_assets_are_served(proxy):
    assert request(proxy, "/static/.vite/manifest.json")[0] == 200
    assert request(proxy, "/static/main.js")[2] == b"/* synthetic asset */"


def test_storage_symlink_cannot_escape_alias(proxy):
    assert request(proxy, "/escape", {"Cookie": "session=synthetic-test"})[0] == 403
