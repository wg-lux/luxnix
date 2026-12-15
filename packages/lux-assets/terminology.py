"""Public bundle inspection and the fixed, opt-in LuxNix host command."""

import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

STATE = Path("/var/lib/lux-terminology")
CURRENT = STATE / "current.env"
REQUEST = STATE / "request.json"
STORE = re.compile(r"/nix/store/[a-z0-9]{32}-lux-terminology")
WEB = "lx-annotate.service"


def output(*args):
    return subprocess.check_output(args, text=True, timeout=60).strip()


def describe(directory, helper):
    """The public input directory is a complete release, never a checkout."""
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Expected a dedicated public release directory")
    pins = []
    vocabulary = None
    for item in sorted(directory.iterdir()):
        if item.name == "site.yml":
            output(helper, "pin-vocabulary", item)
            vocabulary = output(helper, "digest", item)
        elif item.is_dir() and re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9_.+-]*", item.name
        ):
            name, version = item.name.split("@")
            pins.append(
                dict(name=name, version=version, sha256=output(helper, "digest", item))
            )
        else:
            raise ValueError("Expected only site.yml and module@version directories")
    return dict(
        release=output(helper, "digest", directory),
        vocabulary=vocabulary,
        packages=pins,
    )


def status(hostname, certificate):
    output("systemctl", "is-active", WEB)
    response = json.loads(
        output(
            "curl",
            "--disable",
            "--fail",
            "--silent",
            "--show-error",
            "--noproxy",
            "*",
            "--max-time",
            "15",
            "--max-filesize",
            "4194304",
            "--cacert",
            certificate,
            "--resolve",
            f"{hostname}:443:127.0.0.1",
            f"https://{hostname}/dtypes-api/terminology/bundles",
        )
    )

    def identity(bundle):
        return bundle["module_name"] + "@" + bundle["version"]

    current = CURRENT.read_text().splitlines()[0] if CURRENT.exists() else ""
    if current and not re.fullmatch("LUX_TERMINOLOGY_RELEASE=[a-f0-9]{64}", current):
        raise ValueError("Invalid local release marker")
    release = current.partition("=")[2] or "initial"
    confirmed = STATE / "confirmed"
    return dict(
        release=release,
        verified=confirmed.exists() and confirmed.read_text() == release,
        revision=response["revision"],
        active=identity(response["active"]) if response["active"] else None,
        bundles=sorted(identity(item) for item in response["bundles"]),
    )


def write(path, data):
    temporary = path.with_suffix(".new")
    with temporary.open("w") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def publish(
    helper, hostname, certificate, imports, phase, store, expected, revision, release
):
    if (
        os.geteuid()
        or phase not in ("prepare", "publish")
        or not STORE.fullmatch(store)
    ):
        raise ValueError("Invalid root release request")
    os.umask(0o022)
    STATE.mkdir(mode=0o755, exist_ok=True)
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan = describe(Path(store), helper)
        before = status(hostname, certificate)
        if (plan["release"], before["release"], before["revision"]) != (
            release,
            expected,
            revision,
        ):
            raise ValueError("Release or registry drift")

        # Only the application service handles package parsing and registration.
        def job(action):
            unit = "lux-terminology-job.service"
            write(REQUEST, json.dumps(dict(plan, phase=action, store=store)))
            try:
                subprocess.run(["systemctl", "start", unit], check=True)
            finally:
                REQUEST.unlink()

        job(phase)
        if phase == "prepare":
            return before
        previous = CURRENT.read_text() if CURRENT.exists() else ""
        environment = f"LUX_TERMINOLOGY_RELEASE={release}\n"
        if digest := plan["vocabulary"]:
            environment += (
                f"LX_DTYPES_STUDY_VOCABULARY_PATH={imports}/lux-{digest}.yml\n"
            )
        wanted = {p["name"] + "@" + p["version"] for p in plan["packages"]}
        write(CURRENT, environment)
        try:
            job("verify")
            subprocess.run(["systemctl", "restart", WEB], check=True)
            for _ in range(30):
                try:
                    after = status(hostname, certificate)
                    if (
                        after["release"] == release
                        and after["active"] == before["active"]
                        and wanted <= set(after["bundles"])
                    ):
                        write(STATE / "confirmed", release)
                        return dict(after, verified=True)
                except (subprocess.CalledProcessError, json.JSONDecodeError):
                    pass
                time.sleep(2)
            raise ValueError("Live terminology verification failed")
        except Exception:
            if previous:
                write(CURRENT, previous)
            else:
                CURRENT.unlink()
            subprocess.run(["systemctl", "restart", WEB], check=True)
            raise


if __name__ == "__main__":
    helper, hostname, certificate, imports, *args = sys.argv[1:]
    result = (
        status(hostname, certificate)
        if args == ["status"]
        else publish(helper, hostname, certificate, imports, *args)
    )
    print(json.dumps(result, sort_keys=True))
