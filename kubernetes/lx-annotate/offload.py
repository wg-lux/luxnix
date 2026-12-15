"""Render one optional server CronJob from a reviewed Celery Deployment."""

import argparse
from pathlib import Path
import shlex

import yaml

# Runs in the worker parent. Keep prefork, task acknowledgements and retries
# under Celery's control. Deselect before dispatch, including on reconnection.
ONCE = """
import os, sys
from celery import signals
from celery.worker import state
from lx_annotate.celery import app

queue = os.environ[sys.argv[1]]
received = False

@signals.task_received.connect
def claim(sender, request, **kwargs):
    global received
    received = True
    sender.cancel_task_queue(queue)
    def drained():
        if request.id not in state.requests and request.acknowledged:
            state.should_stop = 0
    sender.timer.call_repeatedly(1, drained)

@signals.worker_ready.connect
def ready(sender, **kwargs):
    def idle():
        if not received:
            state.should_stop = 0
    sender.timer.call_after(15, idle)

app.conf.update(CELERY_WORKER_ENABLE_REMOTE_CONTROL=False)
sys.exit(app.worker_main(["worker", "--queues=" + queue, *sys.argv[2:]]))
"""


def render(pool):
    source = Path(__file__).with_name("worker-deployment.yaml")
    deployment = next(
        item
        for item in yaml.safe_load_all(source.read_text())
        if item["metadata"]["name"] == f"lx-annotate-worker-{pool}"
    )
    template = deployment["spec"]["template"]
    pod = template["spec"]
    (worker,) = pod["containers"]
    args = shlex.split(worker["args"][0])
    queue = f"CELERY_{pool.upper()}_QUEUE"
    args.remove("--queues=${" + queue + "}")
    worker["command"] = ["python", "-c", ONCE]
    worker["args"] = [queue, *args[args.index("worker") + 1 :]]
    pod.update(restartPolicy="Never", automountServiceAccountToken=False)
    pod["nodeSelector"] = {"luxnix.org/compute": "server"}
    if pool == "training":
        pod["nodeSelector"]["luxnix.org/training"] = "dedicated"
    # A Job pod must never match the long-running worker Deployment selector.
    template["metadata"]["labels"]["app.kubernetes.io/component"] = f"offload-{pool}"
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {"name": f"lx-offload-{pool}", "namespace": "lx-annotate"},
        "spec": {
            "schedule": "* * * * *",
            "concurrencyPolicy": "Forbid",
            "startingDeadlineSeconds": 30,
            "jobTemplate": {"spec": {"backoffLimit": 0, "template": template}},
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pool", choices=["pipeline", "inference", "training"])
    print(yaml.safe_dump(render(parser.parse_args().pool), sort_keys=False))
