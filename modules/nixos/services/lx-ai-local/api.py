"""One systemd socket connection. Only site configuration supplies kubectl arguments."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ACTOR = "luxnix.org/actor-id"
APPROVAL = "luxnix.org/approval-sha256"


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def kubectl(command, *args, payload=b""):
    return subprocess.run(
        [*command, *args, "-o", "json"],
        input=payload,
        capture_output=True,
        check=True,
        timeout=5,
    ).stdout


def state(job, expected, digest):
    """Verify approval and ownership on every Kubernetes response, including retries."""
    metadata = job["metadata"]
    annotations = metadata["annotations"]
    if (
        job["apiVersion"] != "batch/v1"
        or job["kind"] != "Job"
        or any(metadata[k] != expected[k] for k in ("name", "namespace"))
        or metadata.get("deletionTimestamp")
        or "ttlSecondsAfterFinished" in job["spec"]
        or annotations[APPROVAL] != digest
        or annotations[ACTOR] != expected["annotations"][ACTOR]
    ):
        raise ValueError("Unexpected Job")
    status = job.get("status", {})
    terminal = [
        c["type"] for c in status.get("conditions", []) if c["status"] == "True" and c["type"] in ("Complete", "Failed")
    ]
    if terminal:
        (condition,) = terminal
        return "succeeded" if condition == "Complete" else "failed"
    return "running" if status.get("active", 0) > 0 else "pending"


def handle(line, executable, credential, source, job_id, center):
    request = json.loads(line.decode("utf-8"), object_pairs_hook=unique)
    identity = {"job_id": job_id, "center_id": int(center)}
    if (
        not isinstance(request, dict)
        or request.keys() != {"action", "actor_id", *identity}
        or request["action"] not in ("submit", "status")
        or request["job_id"] != job_id
        or type(request["center_id"]) is not int
        or request["center_id"] != identity["center_id"]
        or type(request["actor_id"]) is not int
        or request["actor_id"] <= 0
    ):
        return {"error": "not_found"}

    data = Path(source).read_bytes()
    digest = hashlib.sha256(f"{job_id}:{center}:".encode() + data).hexdigest()
    job = json.loads(data)
    metadata = job["metadata"]
    name = metadata["name"] = metadata.pop("generateName") + job_id
    metadata.setdefault("annotations", {}).update({ACTOR: str(request["actor_id"]), APPROVAL: digest})
    command = [
        executable,
        f"--kubeconfig={credential}",
        "--cache-dir=/tmp/lx-ai-cache",
        f"--namespace={metadata['namespace']}",
        "--request-timeout=4s",
    ]
    get = ("get", "job", name, "--ignore-not-found")
    result = kubectl(command, *get)
    if not result:
        if request["action"] == "status":
            return {**identity, "state": "ready"}
        try:
            result = kubectl(command, "create", "-f", "-", payload=json.dumps(job).encode())
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            # A competing submitter or lost response may have created this exact Job.
            result = kubectl(command, *get)
    return {**identity, "state": state(json.loads(result), metadata, digest)}


def respond(line, *args):
    try:
        if line.endswith(b"\n") and len(line) <= 1024:
            return handle(line, *args)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError, RecursionError):
        pass
    return {"error": "unavailable"}


if __name__ == "__main__":
    print(json.dumps(respond(sys.stdin.buffer.readline(1025), *sys.argv[1:])))
