from __future__ import annotations

import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import time

import pytest

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
K8S_DIR = REPO_ROOT / "kubernetes/lx-annotate"


def _read(name: str) -> str:
    return (K8S_DIR / name).read_text(encoding="utf-8")


def _all_yaml() -> str:
    return "\n---\n".join(
        path.read_text(encoding="utf-8") for path in sorted(K8S_DIR.glob("*.yaml"))
    )


def test_lx_annotate_kustomization_lists_cluster_runtime_artifacts() -> None:
    source = _read("kustomization.yaml")

    for resource in [
        "web-deployment.yaml",
        "worker-deployment.yaml",
        "service.yaml",
        "ingress.yaml",
        "configmap.yaml",
        "secret.yaml",
        "pvc.yaml",
        "cronjobs.yaml",
    ]:
        assert f"  - {resource}" in source

    assert "migrate-job.yaml" not in source
    assert "load-base-data-job.yaml" not in source
    assert "  - bootstrap-job.yaml" not in source
    assert "Run bootstrap-job.yaml explicitly" in source


def test_lx_annotate_kubernetes_web_worker_and_migration_shapes_exist() -> None:
    source = _all_yaml()

    assert "kind: Deployment" in source
    assert "name: lx-annotate-web" in source
    assert "name: lx-annotate-worker-maintenance" in source
    assert "name: lx-annotate-worker-pipeline" in source
    assert "lx-annotate-worker-frame-extraction" not in source
    assert "name: lx-annotate-worker-inference" in source
    assert "name: lx-annotate-worker-training" in source
    assert "replicas: 0" in source
    assert "kind: Job" in source
    assert "generateName: lx-annotate-bootstrap-" in source
    assert "name: lx-annotate-migrate" not in source
    assert "name: lx-annotate-load-base-data" not in source
    assert "kind: Service" in source
    assert "kind: Ingress" in source
    assert "kind: PersistentVolumeClaim" in source
    assert "name: lx-annotate-data" in source


def test_lx_annotate_kubernetes_uses_external_services_and_shared_secrets() -> None:
    source = _all_yaml()
    cronjobs = _read("cronjobs.yaml")

    assert "postgres.lx-annotate.svc.cluster.local" in source
    assert "rediss://redis.lx-annotate.svc.cluster.local:6379/1" in source
    assert "CELERY_DEFAULT_QUEUE: default" in source
    assert "CELERY_PIPELINE_QUEUE: pipeline" in source
    assert "CELERY_FRAME_EXTRACTION" not in source
    assert "CELERY_INFERENCE_QUEUE: inference" in source
    assert 'CELERY_FFMPEG_MEDIA_REQUIRE_SECURE_TRANSPORT: "true"' in source
    assert 'CELERY_BROKER_SECURE_TRANSPORT_CONFIRMED: "false"' in source
    assert "VIDEO_TEMPORAL_INFERENCE_JOB_MODE: celery" in source
    assert "LX_ANNOTATE_MASTER_KEY_FILE: /run/secrets/lx-annotate/master-key" in source
    assert "secretName: lx-annotate-secret" in source
    assert "key: master-key" in source
    assert cronjobs.count("key: DJANGO_SECRET_KEY") >= 4
    assert cronjobs.count("key: DJANGO_DB_PASSWORD") >= 4
    assert "mountPath: /var/lib/lx-annotate/data" in source


def test_lx_annotate_kubernetes_web_probes_and_resources_are_declared() -> None:
    web = _read("web-deployment.yaml")
    worker = _read("worker-deployment.yaml")

    assert "startupProbe:" in web
    assert "readinessProbe:" in web
    assert "wait-for-bootstrap" in web
    assert "release-${LX_ANNOTATE_RELEASE_ID}.ready" in web
    assert "wait-for-bootstrap" in worker
    assert "release-${LX_ANNOTATE_RELEASE_ID}.ready" in worker
    assert "socket.create_connection" in web
    assert "resources:" in web
    assert "requests:" in web
    assert "limits:" in web
    assert "resources:" in worker
    assert "celery -A lx_annotate.celery:app worker" in worker
    assert '--queues="${CELERY_MAINTENANCE_QUEUE},${CELERY_DEFAULT_QUEUE}"' in worker
    assert '--queues="${CELERY_PIPELINE_QUEUE}"' in worker
    assert '--queues="${CELERY_INFERENCE_QUEUE}"' in worker
    assert '--queues="${CELERY_TRAINING_QUEUE}"' in worker
    assert "--prefetch-multiplier=1" in worker


def test_lx_annotate_kubernetes_release_is_consistent() -> None:
    source = _all_yaml()

    assert 'LX_ANNOTATE_RELEASE_ID: "0.5.1"' in source
    assert "ghcr.io/wg-lux/lx-annotate:0.4.6" not in source
    assert source.count("ghcr.io/wg-lux/lx-annotate:0.5.1") >= 10


def test_lx_annotate_kubernetes_singleton_batch_workloads_forbid_overlap() -> None:
    cronjobs = _read("cronjobs.yaml")
    bootstrap = _read("bootstrap-job.yaml")

    assert cronjobs.count("kind: CronJob") >= 4
    assert cronjobs.count("concurrencyPolicy: Forbid") >= 4
    assert cronjobs.count("release-${LX_ANNOTATE_RELEASE_ID}.ready") >= 4
    assert "run_filewatcher" in cronjobs
    assert "--process-existing-once" in cronjobs
    assert "import_sap_ish_zip" in cronjobs
    assert "export-frames" in cronjobs
    assert "migrate_media_storage" in cronjobs
    assert "generateName: lx-annotate-bootstrap-" in bootstrap
    assert "namespace: lx-annotate" in bootstrap
    assert bootstrap.index("migrate --noinput") < bootstrap.index("load_base_db_data")


def test_web_service_requires_proxy_and_release_assets() -> None:
    pod = yaml.safe_load(_read("web-deployment.yaml"))["spec"]["template"]["spec"]
    web, proxy = pod["containers"]
    assert web["resources"]["requests"]["cpu"] == "2"
    assert proxy["resources"]["requests"]["cpu"] == "1"
    assert "prepare_web_assets" in web["args"][0]
    assert "daphne -b 127.0.0.1" in web["args"][0]
    service = yaml.safe_load(_read("service.yaml"))
    target = service["spec"]["ports"][0]["targetPort"]
    assert proxy["ports"] == [{"name": target, "containerPort": 8080}]
    assert proxy["readinessProbe"]["httpGet"]["path"] == "/static/.vite/manifest.json"
    assert proxy["securityContext"]["readOnlyRootFilesystem"] is True
    mounts = {mount["name"]: mount for mount in proxy["volumeMounts"]}
    assert mounts["data"]["readOnly"] and mounts["static"]["readOnly"]
    assert "master-key" not in mounts
    assert "env" not in proxy and "envFrom" not in proxy
    assert "  - media-proxy.yml" in _read("kustomization.yaml")


def test_server_job_preserves_worker_contract_and_priority():
    render = runpy.run_path(str(K8S_DIR / "offload.py"))["render"]
    requests = {}
    for pool in ("pipeline", "inference", "training"):
        job = render(pool)
        assert job["spec"]["concurrencyPolicy"] == "Forbid"
        spec = job["spec"]["jobTemplate"]["spec"]
        assert spec["backoffLimit"] == 0
        pod = spec["template"]["spec"]
        assert (
            pod["restartPolicy"] == "Never" and not pod["automountServiceAccountToken"]
        )
        assert pod["nodeSelector"]["luxnix.org/compute"] == "server"
        assert pod["initContainers"][0]["name"] == "wait-for-bootstrap"
        (worker,) = pod["containers"]
        assert worker["args"][0] == f"CELERY_{pool.upper()}_QUEUE"
        assert {
            "--concurrency=1",
            "--prefetch-multiplier=1",
            "--max-tasks-per-child=1",
        } <= set(worker["args"])
        compile(worker["command"][2], "<offload>", "exec")
        requests[pool] = worker["resources"]["requests"]["cpu"]
    assert requests == {"pipeline": "1", "inference": "500m", "training": "100m"}
    assert worker["resources"]["limits"]["nvidia.com/gpu"] == 1
    assert pod["nodeSelector"]["luxnix.org/training"] == "dedicated"


def test_one_delivery_per_server_process(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith(("CELERY_", "DJANGO_")):
            monkeypatch.delenv(name)
    celery = pytest.importorskip("celery")
    redis = pytest.importorskip("redis")
    if not shutil.which("redis-server"):
        pytest.skip("requires a local Redis executable")
    socket = tmp_path / "r.sock"
    server = subprocess.Popen(
        [
            "redis-server",
            "--port",
            "0",
            "--unixsocket",
            str(socket),
            "--save",
            "",
            "--dir",
            str(tmp_path),
        ],
        stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if socket.exists():
                break
            time.sleep(0.05)
        client = redis.Redis(unix_socket_path=str(socket))
        broker = f"redis+socket://{socket}"
        app = celery.Celery("check", broker=broker, backend=broker, fixups=[])
        ids = [
            app.send_task("celery.accumulate", args=[i], queue="pipeline").id
            for i in range(2)
        ]
        render = runpy.run_path(str(K8S_DIR / "offload.py"))["render"]
        worker = render("pipeline")["spec"]["jobTemplate"]["spec"]["template"]["spec"][
            "containers"
        ][0]
        code = worker["command"][2].replace(
            "from lx_annotate.celery import app",
            "from celery import Celery\n"
            f"app = Celery('check', broker={broker!r}, backend={broker!r}, fixups=[])",
        )
        for remaining in (1, 0, 0):
            subprocess.run(
                [sys.executable, "-c", code, *worker["args"]],
                env=dict(os.environ, CELERY_PIPELINE_QUEUE="pipeline"),
                timeout=35,
                check=True,
                capture_output=True,
            )
            assert client.llen("pipeline") == remaining
            assert (
                client.exists(*(f"celery-task-meta-{key}" for key in ids))
                == 2 - remaining
            )
    finally:
        server.terminate()
        server.wait(timeout=5)
