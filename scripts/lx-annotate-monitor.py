"""Open the site dashboard or request one site's eligible Hub Export jobs."""

import argparse
import hmac
import json
import re
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lx_administration.safe_switch import FRESH, REPO_ROOT, SafeSwitchError, run, tool

PAGE = Path(__file__).with_suffix(".html")
SSH_REGISTRY = REPO_ROOT / "conf/ssh-host-keys/known_hosts"
INVENTORY = REPO_ROOT / "ansible/inventory/hosts.ini"
ACTIONS = ("status", "offload")


def resolve(host: str, user: str) -> str:
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9-]*", host)
        or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user)
        or user in {"root", "endoreg-service-user"}
    ):
        raise ValueError("Invalid inventory alias or personal SSH login")
    variables = json.loads(
        run(tool("ansible-inventory"), "-i", INVENTORY, "--host", host)
    )
    address = variables.get("ansible_host") if isinstance(variables, dict) else None
    if not isinstance(address, str) or not re.fullmatch(r"[a-zA-Z0-9.:_-]+", address):
        raise ValueError("An addressed inventory host is required")
    return f"{user}@{address}"


def invoke(target: str, action: str) -> dict:
    if action not in ACTIONS:
        raise ValueError("Unknown operation")
    output = subprocess.run(
        [
            "ssh",
            "-F",
            "/dev/null",
            "-T",
            "-n",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f'UserKnownHostsFile="{SSH_REGISTRY}"',
            "-o",
            "GlobalKnownHostsFile=/dev/null",
            "-o",
            "UpdateHostKeys=no",
            "-o",
            "HostKeyAlgorithms=ssh-ed25519",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "ClearAllForwardings=yes",
            "-o",
            "ForwardAgent=no",
            *FRESH,
            "--",
            target,
            "sudo",
            "-n",
            "-u",
            "endoreg-service-user",
            "/run/current-system/sw/bin/lx-annotate-site-monitor",
            action,
        ],
        capture_output=True,
        check=True,
        timeout=30 if action == "status" else 900,
    )
    # Never relay SSH diagnostics, startup logs or arbitrary response envelopes.
    # Django production settings print banners before the command's JSON line.
    data = json.loads(output.stdout.rstrip().rsplit(b"\n", 1)[-1])
    keys = (
        {"checks", "jobs", "blocked"}
        if action == "status"
        else {
            "discovered_count",
            "eligible_count",
            "queued_count",
            "already_registered_count",
            "skipped_count",
        }
    )
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError("Invalid site response")
    if action == "offload" and any(
        type(count) is not int or count < 0 for count in data.values()
    ):
        raise ValueError("Invalid transfer counts")
    return data


def reachability_error(exc: Exception) -> str:
    """Expose only fixed descriptions, never SSH output or target details."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "Status timed out · reachability unknown"
    if isinstance(exc, subprocess.CalledProcessError):
        if exc.returncode != 255:
            return "SSH reachable · site command failed"
        diagnostic = (exc.stderr or b"").lower()
        for marker, message in (
            (b"could not resolve hostname", "Address resolution failed"),
            (b"no route to host", "Host unreachable · no route"),
            (b"network is unreachable", "Network unreachable"),
            (b"connection refused", "SSH connection refused"),
            (b"connection timed out", "SSH connection timed out"),
            (b"host key verification failed", "SSH host key verification failed"),
            (b"permission denied", "SSH authentication failed"),
        ):
            if marker in diagnostic:
                return message
        return "SSH failed · reachability unknown"
    if isinstance(exc, ValueError):
        return "SSH reachable · invalid site response"
    return "Controller check failed · reachability unknown"


def handler_for(targets: dict[str, str], token: str):
    locks = {host: threading.Lock() for host in targets}
    confirmations: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            # Neither credentials nor remote output belongs in HTTP logs.
            pass

        def respond(self, status, data):
            html = isinstance(data, bytes)
            body = data if html else json.dumps(data).encode()
            self.send_response(status)
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8" if html else "application/json",
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if (
                self.path != "/"
                or self.headers.get("Host") != self.server.server_name_port
            ):
                return self.respond(404, {})
            self.respond(200, PAGE.read_bytes())

        def do_POST(self):
            host = self.server.server_name_port
            if (
                self.headers.get("Host") != host
                or self.headers.get("Origin") != f"http://{host}"
                or not hmac.compare_digest(
                    self.headers.get("Authorization", "").encode(),
                    f"Bearer {token}".encode(),
                )
            ):
                return self.respond(403, {})
            if self.path == "/sites":
                return self.respond(200, list(targets))
            action, _, site = self.path[1:].partition("/")
            if site not in targets or action not in ACTIONS:
                return self.respond(404, {})
            lock = locks[site]
            if not lock.acquire(blocking=False):
                return self.respond(409, {})
            try:
                previous = confirmations.pop(site, None)
                if action == "offload" and (
                    not previous or self.headers.get("X-Confirmation") != previous
                ):
                    return self.respond(409, {})
                data = invoke(targets[site], action)
                if action == "status" and data["blocked"] is None:
                    confirmations[site] = data["confirmation"] = secrets.token_urlsafe(
                        24
                    )
                status = 200
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                status = 502
                data = (
                    {"reachability": reachability_error(exc)}
                    if action == "status"
                    else {}
                )
            finally:
                lock.release()
            return self.respond(status, data)

    return Handler


class Dashboard(ThreadingHTTPServer):
    def __init__(self, targets: dict[str, str], token: str):
        super().__init__(("127.0.0.1", 0), handler_for(targets, token))
        self.server_name_port = f"127.0.0.1:{self.server_port}"


def offload(site: str, target: str) -> None:
    """Confirm one fresh, unblocked site check and submit exactly once."""
    try:
        status = invoke(target, "status")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(reachability_error(exc)) from None
    if status["blocked"] is not None:
        raise SystemExit("Offload blocked. Review Hub Export on the site.")

    print(
        f"Send all eligible videos from {site} ({target}) to its configured hub, "
        "including eligible retries.\nExisting retention policies stay in force. "
        "New processed copies may be removed after verified receipt. Originals stay local."
    )
    expected = f"offload {site}"
    try:
        confirmed = input(f"Type '{expected}' to continue: ") == expected
    except (EOFError, KeyboardInterrupt):
        confirmed = False
    if not confirmed:
        raise SystemExit("Cancelled. No offload requested.")

    try:
        counts = invoke(target, "offload")
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit(
            "Offload outcome unknown. Check Hub Export before requesting another transfer."
        ) from None
    print(json.dumps(counts, sort_keys=True))
    print("Queued jobs are pending. Check Hub Export for completion and receipts.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--user", required=True, help="Personal SSH and LX-Annotate login"
    )
    parser.add_argument(
        "--offload", action="store_true",
        help="Confirm and queue eligible videos from one site to its configured hub",
    )
    parser.add_argument("hosts", nargs="+")
    args = parser.parse_args(argv)
    if args.offload and (
        len(args.hosts) != 1 or not sys.stdin.isatty() or not sys.stdout.isatty()
    ):
        parser.error("--offload requires one site and an interactive terminal.")
    if not sys.stdout.isatty():
        parser.error(
            "Use an interactive terminal to protect the dashboard session code."
        )
    try:
        targets = {host: resolve(host, args.user) for host in args.hosts}
    except (OSError, ValueError, SafeSwitchError, subprocess.SubprocessError):
        parser.error("Check the inventory, personal SSH login and controller tools.")
    if args.offload:
        site = args.hosts[0]
        return offload(site, targets[site])
    token = secrets.token_urlsafe(32)
    with Dashboard(targets, token) as server:
        print(
            f"Open http://{server.server_name_port}/\nSession code: {token}\nCtrl+C ends access."
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
