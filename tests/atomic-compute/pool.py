"""Test temporary TLS Redis, two Celery workers and rootless Podman."""

import base64
import json
import os
import select
import signal
import socket
import ssl
from http.client import HTTPSConnection
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from socketserver import BaseRequestHandler, TCPServer
from threading import Event, Thread
from unittest.mock import patch

from redis import RedisError


def wait_for(check, seconds=35, interval=0.1):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except RedisError:
            pass
        time.sleep(interval)
    raise TimeoutError("compute pool did not converge")


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=20)


def test_pool(lx, root, worker_python, cluster=None):
    sys.path.insert(0, str(lx))
    from django.conf import settings

    settings.configure()
    from celery.exceptions import Retry
    from lx_annotate import tasks
    from lx_annotate.atomic_compute import AtomicCompute

    worker = Path(__file__).resolve().parents[2] / "packages/atomic-compute/worker.py"
    subprocess.run(
        [worker_python, worker, "--check-local", socket.gethostname(), root],
        check=True,
        timeout=100,
    )
    with TemporaryDirectory() as directory, ExitStack() as stack:
        tmp = Path(directory)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cert = str(tmp / "cert.pem")
        key = str(tmp / "key.pem")
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                key,
                "-out",
                cert,
            ],
            check=True,
            stderr=subprocess.PIPE,
        )
        broker = subprocess.Popen(
            [
                "redis-server",
                "--bind",
                "127.0.0.1",
                "--port",
                "0",
                "--tls-port",
                str(port),
                "--tls-cert-file",
                cert,
                "--tls-key-file",
                key,
                "--tls-ca-cert-file",
                cert,
                "--tls-auth-clients",
                "yes",
                "--dir",
                directory,
                "--save",
                "",
            ],
            stdout=subprocess.DEVNULL,
        )
        stack.callback(stop, broker)
        client = AtomicCompute("localhost", port, ca=cert, cert=cert, key=key)
        wait_for(client._results.ping)
        assert broker.poll() is None
        wrong_host = AtomicCompute("127.0.0.1", port, ca=cert, cert=cert, key=key)
        try:
            wrong_host._results.ping()
        except RedisError:
            pass
        else:
            raise AssertionError("certificate hostname mismatch was accepted")

        registry = tmp / "registry"
        registry.mkdir()
        (registry / "timeline_span").symlink_to(root / "timeline_span")
        # A registered processor whose OCI root is missing its executable.
        (registry / "broken").mkdir()

        def start(name):
            log = tmp / name
            process = subprocess.Popen(
                [
                    worker_python,
                    str(worker),
                    "--host",
                    "localhost",
                    "--port",
                    str(port),
                    "--ca",
                    cert,
                    "--cert",
                    cert,
                    "--key",
                    key,
                    "--root",
                    str(registry),
                    "--slots",
                    "1",
                    "--hostname",
                    f"atomic@{name}",
                ],
                stdout=stack.enter_context(log.open("w")),
                stderr=subprocess.STDOUT,
            )
            stack.callback(stop, process)

            def ready():
                if process.poll() is not None:
                    raise RuntimeError(log.read_text()[-1500:])
                return "ready." in log.read_text()

            wait_for(ready)
            return process

        # Exercise the actual site task with synthetic PTS and no clinical DB.
        settings.LX_ATOMIC_TIMELINE_AUDIT = True
        settings.LX_ATOMIC_BROKER = dict(
            host="localhost", port=str(port), ca=cert, cert=cert, key=key
        )
        audit = tasks.audit_timeline_sample
        with (
            patch.object(tasks, "_timeline_sample", return_value=[-2, 0, 9]) as read,
            patch.object(audit, "retry", side_effect=Retry) as retry_poll,
        ):
            try:
                audit.run(123)
            except Retry:
                args = retry_poll.call_args.kwargs["args"]
            else:
                raise AssertionError("an unconsumed request cannot have a receipt")
            wire = json.loads(client._results.lindex("lx.atomic.v1", 0))
            headers = wire["headers"]
            assert headers["id"] == headers["root_id"] == args[1]
            assert headers["parent_id"] is None
            assert headers["origin"] == "atomic-client"
            assert headers["argsrepr"] == "(redacted)"
            body = json.loads(base64.b64decode(wire["body"]))
            assert body[:2] == [["timeline_span", [0, 2, 11]], {}]
            assert not any(body[2].values())
            first = start("one")
            second = start("two")
            wait_for(lambda: client.result(args[1]))
            result = audit.run(*args)
            assert result == {"status": "done", "result": 11}
            read.assert_called_once_with(123)
        jobs = [client.submit("timeline_span", [1, 4, 12]) for _ in range(10)]
        wait_for(lambda: all(client.result(job) for job in jobs))
        assert all(
            client.result(job) == {"status": "done", "result": 11} for job in jobs
        )
        for name in ("one", "two"):
            assert any(f"[{job}] received" in (tmp / name).read_text() for job in jobs)
        # A replay with a previously published ID must not replace its result.
        with patch("lx_annotate.atomic_compute.uuid4", return_value=jobs[0]):
            client.submit("timeline_span", [1, 2])
        wait_for(
            lambda: sum(
                (tmp / n).read_text().count(f"[{jobs[0]}] succeeded")
                for n in ("one", "two")
            )
            == 2
        )
        assert client.result(jobs[0]) == {"status": "done", "result": 11}
        stop(first)

        @contextmanager
        def suspended_job(parent, release):
            # Suspend only after a prefork child has launched a real container.
            (child,) = (
                Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
            )
            handle = os.pidfd_open(int(child))
            try:
                job = client.submit("timeline_span", [1, 21])
                running = Path(f"/proc/{child}/task/{child}/children")
                wait_for(lambda: running.read_text().strip(), seconds=5, interval=0.002)
                signal.pidfd_send_signal(handle, signal.SIGSTOP)
                try:
                    assert client.result(job) is None
                    yield job
                finally:
                    signal.pidfd_send_signal(handle, release)
            finally:
                os.close(handle)

        with suspended_job(second.pid, signal.SIGKILL) as lost:
            replacement = start("replacement")
        wait_for(lambda: client.result(lost))
        assert client.result(lost) == {"status": "done", "result": 20}
        assert (
            sum(
                (tmp / n).read_text().count(f"[{lost}] received")
                for n in ("two", "replacement")
            )
            >= 2
        )
        retry = client.submit("broken", [])
        invalid = client.submit("timeline_span", [2, 1])
        unknown = client.submit("not_registered", [])
        final = client.submit("timeline_span", [10, 14])
        wait_for(lambda: all(client.result(job) for job in (invalid, unknown, final)))
        assert (
            client.result(invalid)
            == client.result(unknown)
            == {"status": "unresolvable"}
        )
        assert client.result(final) == {"status": "done", "result": 4}
        wait_for(lambda: client.result(retry))
        assert client.result(retry) == {"status": "retry"}
        assert (
            sum(
                (tmp / n).read_text().count(f"[{retry}] received")
                for n in ("two", "replacement")
            )
            == 4
        )
        print("Balanced, drained, recovered lost work and exhausted retries.")
        if not cluster:
            return
        stop(second)
        stop(replacement)
        # Reuse the disposable localhost certificate only in this isolated test.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            address = f"localhost:{sock.getsockname()[1]}"
        config = tmp / "cluster.json"
        config.write_text(
            json.dumps(
                dict(
                    cluster="test",
                    site="local",
                    catalog=root.name,
                    address=address,
                    ca=cert,
                    cert=cert,
                    key=key,
                    node="localhost",
                    slots=2,
                    interval=1,
                    lease=4,
                    members={"localhost": 2},
                    metricsClient="monitor",
                )
            )
        )
        env = dict(os.environ, RUNTIME_DIRECTORY=directory, STATE_DIRECTORY=directory)
        env.pop("CREDENTIALS_DIRECTORY", None)

        # Only the agent traverses the relay. Certificates and TLS remain end to end.
        isolated = Event()

        class HeartbeatRelay(BaseRequestHandler):
            def handle(self):
                if isolated.is_set():
                    return
                try:
                    with socket.create_connection(
                        ("127.0.0.1", int(address.split(":")[1])), timeout=2
                    ) as upstream:
                        peers = (self.request, upstream)
                        while not isolated.is_set():
                            readable, _, _ = select.select(peers, [], [], 2)
                            if not readable:
                                return
                            for source in readable:
                                chunk = source.recv(16384)
                                if not chunk:
                                    return
                                target = (
                                    upstream if source is self.request else self.request
                                )
                                target.sendall(chunk)
                except (ConnectionError, TimeoutError):
                    return

        relay = stack.enter_context(TCPServer(("127.0.0.1", 0), HeartbeatRelay))
        relay_thread = Thread(target=relay.serve_forever)
        relay_thread.start()
        stack.callback(relay_thread.join)
        stack.callback(relay.shutdown)
        agent_config = tmp / "agent.json"
        agent_config.write_text(
            json.dumps(
                {
                    **json.loads(config.read_text()),
                    "address": f"localhost:{relay.server_address[1]}",
                }
            )
        )

        def launch(role, *args):
            process = subprocess.Popen(
                [cluster, role, agent_config if role == "agent" else config, *args],
                env=env,
                stdout=stack.enter_context((tmp / role).open("a")),
                stderr=subprocess.STDOUT,
            )
            stack.callback(stop, process)
            return process

        def control(*args):
            result = subprocess.run([cluster, *args], env=env, capture_output=True)
            if result.returncode:
                raise RuntimeError(result.stderr.decode())
            return json.loads(result.stdout)["localhost"]

        def check_drained(*nodes):
            return (
                subprocess.run(
                    [cluster, "check-drained", *nodes], env=env, capture_output=True
                ).returncode
                == 0
            )

        def listening():
            with socket.socket(socket.AF_UNIX) as probe:
                return probe.connect_ex(str(tmp / "control.sock")) == 0

        def await_state(state, slots):
            def observed():
                if server.poll() is not None or agent.poll() is not None:
                    raise RuntimeError(
                        (tmp / "agent").read_text()[-800:]
                        + (tmp / "server").read_text()[-800:]
                    )
                current = control("status")
                return current["State"] == state and current["Running"] == slots

            try:
                wait_for(observed)
            except TimeoutError as error:
                raise TimeoutError(
                    f"Expected {state} with {slots} slots, got {control('status')}. "
                    + (tmp / "agent").read_text()[-500:]
                ) from error

        server = launch("server")
        wait_for(listening)
        duplicate = launch("server")
        assert duplicate.wait(timeout=5) != 0
        assert listening() and server.poll() is None
        command = list(second.args)
        offset = command.index("--slots")
        del command[offset : offset + 2]
        agent = launch("agent", *command)
        await_state("ready", 2)
        # Issue a separate client identity from the disposable loopback CA.
        reader, reader_key = tmp / "monitor.pem", tmp / "monitor.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-CA",
                cert,
                "-CAkey",
                key,
                "-days",
                "1",
                "-subj",
                "/CN=monitor",
                "-addext",
                "subjectAltName=DNS:monitor",
                "-keyout",
                reader_key,
                "-out",
                reader,
            ],
            check=True,
            stderr=subprocess.PIPE,
        )

        def scrape(chain, private_key):
            context = ssl.create_default_context(cafile=cert)
            context.load_cert_chain(chain, private_key)
            connection = HTTPSConnection(address, context=context, timeout=5)
            try:
                connection.request("GET", "/metrics")
                response = connection.getresponse()
                return response.status, response.read()
            finally:
                connection.close()

        assert scrape(cert, key)[0] == 403
        code, metrics = scrape(reader, reader_key)
        assert code == 200 and b"lx_cluster_nodes_ready 1" in metrics
        control("limit", "localhost", "1")
        await_state("ready", 1)

        # Go can launch the consumer from any OS thread.
        (parent,) = [
            child
            for path in Path(f"/proc/{agent.pid}/task").glob("*/children")
            for child in path.read_text().split()
        ]
        # Stop only the disposable Celery parent. The agent can still renew
        # its lease, but cannot claim fresh capacity on the worker's behalf.
        handle = os.pidfd_open(int(parent))
        signal.pidfd_send_signal(handle, signal.SIGSTOP)
        try:
            await_state("starting", 1)
            assert control("status")["Free"] == 0
            code, metrics = scrape(reader, reader_key)
            assert code == 200 and b"lx_cluster_nodes_ready 0" in metrics
            assert b"lx_cluster_worker_active_jobs{" not in metrics
        finally:
            signal.pidfd_send_signal(handle, signal.SIGCONT)
            os.close(handle)
        await_state("ready", 1)
        with suspended_job(parent, signal.SIGCONT) as active:
            await_state("busy", 1)
            control("drain", "localhost")
            await_state("draining", 1)
            assert not check_drained("localhost")
            wait_for(lambda: (tmp / "agent").read_text().count("Warm shutdown") >= 2)
            assert client.result(active) is None
        await_state("drained", 0)
        assert client.result(active) == {"status": "done", "result": 20}
        queued = client.submit("timeline_span", [1, 21])
        stop(server)
        server = launch("server")
        wait_for(listening)
        await_state("drained", 0)
        assert check_drained() and check_drained("localhost")
        assert not check_drained("unknown")
        assert client.result(queued) is None
        control("resume", "localhost")
        assert not check_drained()
        wait_for(lambda: client.result(queued))
        assert client.result(queued) == {"status": "done", "result": 20}
        await_state("ready", 2)
        stop(server)
        wait_for(lambda: (tmp / "agent").read_text().count("Warm shutdown") >= 3)
        lost = client.submit("timeline_span", [2, 12])
        time.sleep(2)
        assert client.result(lost) is None
        server = launch("server")
        wait_for(lambda: client.result(lost))
        assert client.result(lost) == {"status": "done", "result": 10}
        await_state("ready", 2)
        isolated.set()
        wait_for(lambda: control("status")["State"] == "offline")
        wait_for(lambda: (tmp / "agent").read_text().count("Warm shutdown") >= 4)
        assert not check_drained()
        code, metrics = scrape(reader, reader_key)
        assert code == 200 and b"lx_cluster_nodes_registered 0" in metrics
        blocked = client.submit("timeline_span", [1, 23])
        time.sleep(2)
        assert client.result(blocked) is None
        control("drain", "localhost")
        isolated.clear()
        await_state("drained", 0)
        assert check_drained() and client.result(blocked) is None
        control("resume", "localhost")
        wait_for(lambda: client.result(blocked))
        assert client.result(blocked) == {"status": "done", "result": 22}
        print("Isolated agent recovered without bypassing the newer drain.")
        print(
            "Coordinated capacity, persistent drain, lease expiry and recovery passed."
        )


if __name__ == "__main__":
    test_pool(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
