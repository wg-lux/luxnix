"""Consume only the isolated atomic queue. No Django, clinical data or engine API."""

import argparse
import json
import logging
import os
import re
import socket
import ssl
import subprocess
import sys
from pathlib import Path
from uuid import UUID

QUEUE = "lx.atomic.v1"
MAX_RETRIES = 3
RETRY = {"status": "retry"}
INVALID = {"status": "unresolvable"}


def unsigned(value):
    return type(value) is int and 0 <= value < 2**64


def execute(root, name, values):
    if (
        not isinstance(name, str)
        or not re.fullmatch("[a-z][a-z0-9_]{0,62}", name)
        or not isinstance(values, list)
        or len(values) > 4096
        or not all(map(unsigned, values))
    ):
        return INVALID
    data = " ".join(map(str, values)).encode("ascii")
    if len(data) > 65536 or not (root / name).is_dir():
        return INVALID
    try:
        process = subprocess.run(
            [
                "podman",
                "--remote=false",
                "run",
                "--rm",
                "--interactive",
                "--network=none",
                "--no-hosts",
                "--passwd=false",
                "--read-only",
                "--read-only-tmpfs=false",
                "--user=65534:65534",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=16",
                "--memory=128m",
                "--cpus=1",
                "--timeout=60",
                "--log-driver=none",
                "--rootfs",
                str((root / name).resolve(strict=True)),
                "/process",
            ],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=75,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logging.warning("Processor %s failed: %s", name, type(error).__name__)
        return RETRY
    try:
        outcome = json.loads(process.stdout)
    except (ValueError, UnicodeError):
        return INVALID
    if outcome == RETRY:
        return RETRY
    if (
        isinstance(outcome, dict)
        and set(outcome) == {"status", "result"}
        and outcome["status"] == "done"
        and unsigned(outcome["result"])
    ):
        return outcome
    return INVALID


def check_local(hostname, root):
    if socket.gethostname() != hostname:
        raise SystemExit("Run the check on the selected host")
    if os.geteuid() == 0:
        raise SystemExit("Run as an unprivileged user")
    info = subprocess.check_output(
        ["podman", "--remote=false", "info", "--format=json"], timeout=15
    )
    host = json.loads(info)["host"]
    if not host["security"]["rootless"] or host["cgroupVersion"] != "v2":
        raise SystemExit("Rootless Podman with cgroup v2 is required")
    missing = {"cpu", "memory", "pids"}.difference(host["cgroupControllers"])
    if missing:
        raise SystemExit("Missing cgroup controllers: " + ", ".join(sorted(missing)))
    outcome = execute(root, "timeline_span", [100, 120, 171])
    if outcome != {"status": "done", "result": 71}:
        raise SystemExit("Local timeline_span failed. Check the catalog and user namespace")
    print(json.dumps({"host": hostname, "local_compute": "passed"}))


def create_app(host, port, ca, cert, key, root):
    from celery import Celery
    from celery.exceptions import Reject
    from redis import Redis, RedisError

    if any(
        os.getenv(k)
        for k in (
            "CELERY_BROKER_URL",
            "CELERY_BROKER_READ_URL",
            "CELERY_BROKER_WRITE_URL",
        )
    ):
        raise ValueError("Atomic workers cannot inherit another Celery broker")
    tls = dict(
        ssl_ca_certs=ca,
        ssl_certfile=cert,
        ssl_keyfile=key,
        ssl_cert_reqs=ssl.CERT_REQUIRED,
        ssl_check_hostname=True,
    )
    results = Redis(host=host, port=port, ssl=True, socket_timeout=5, **tls)
    app = Celery(
        "atomic", broker=f"rediss://{host}:{port}/0", fixups=[], set_as_current=False
    )
    app.conf.update(
        broker_use_ssl=tls,
        broker_transport_options={"visibility_timeout": 180},
        broker_connection_retry_on_startup=True,
        task_default_queue=QUEUE,
        task_serializer="json",
        accept_content=["json"],
        worker_enable_remote_control=False,
        worker_cancel_long_running_tasks_on_connection_loss=True,
        worker_prefetch_multiplier=1,
        worker_disable_prefetch=True,
    )

    @app.task(
        name=QUEUE,
        bind=True,
        acks_late=True,
        reject_on_worker_lost=True,
        ignore_result=True,
        max_retries=MAX_RETRIES,
        shared=False,
    )
    def run(task, name, values):
        result_key = f"{QUEUE}:result:{UUID(task.request.id)}"
        try:
            if results.exists(result_key):
                return
            outcome = execute(root, name, values)
            if outcome == RETRY and task.request.retries < MAX_RETRIES:
                try:
                    raise task.retry(
                        countdown=2**task.request.retries, argsrepr="(redacted)"
                    )
                except Reject as error:
                    # Celery normally discards the original if retry publication fails.
                    raise Reject("retry publish failed", requeue=True) from error
            # A crash after publication and before ACK only replays a pure operation.
            results.set(result_key, json.dumps(outcome), nx=True, ex=86400)
        except RedisError as error:
            raise Reject("result store unavailable", requeue=True) from error

    return app


if __name__ == "__main__":
    if sys.argv[1:2] == ["--check-local"]:
        parser = argparse.ArgumentParser()
        parser.add_argument("--check-local", required=True, metavar="HOST")
        parser.add_argument("catalog", type=Path)
        options = parser.parse_args()
        check_local(options.check_local, options.catalog)
        raise SystemExit(0)

    if "LX_CLUSTER_STATUS_FD" in os.environ:
        from celery.signals import heartbeat_sent
        from celery.worker.state import active_requests

        descriptor = int(os.environ.pop("LX_CLUSTER_STATUS_FD"))
        os.set_inheritable(descriptor, False)
        os.set_blocking(descriptor, False)

        @heartbeat_sent.connect
        def report_capacity(**_kwargs):
            try:
                os.write(descriptor, f"{len(active_requests)}\n".encode("ascii"))
            except (BlockingIOError, BrokenPipeError):
                # Reporting must never block Celery acknowledgements or warm shutdown.
                pass

    parser = argparse.ArgumentParser()
    for arg in ("host", "ca", "cert", "key", "hostname"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--slots", type=int, required=True)
    args = vars(parser.parse_args())
    slots = args.pop("slots")
    hostname = args.pop("hostname")
    raise SystemExit(
        create_app(**args).worker_main(
            [
                "worker",
                "--loglevel=INFO",
                # The agent expires samples after seven seconds.
                "--heartbeat-interval=2",
                "--without-gossip",
                "--without-mingle",
                f"--hostname={hostname}",
                f"--concurrency={slots}",
                "-Q",
                QUEUE,
            ]
        )
    )
