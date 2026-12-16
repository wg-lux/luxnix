"""The managed Ansible role must not activate systems while activation is disabled.

The role's "Run nho" and "Run nhh" handlers switch a host without the
safe-switch rollback watchdog. They stay defined for a later guarded
replacement, but no task may notify them. Re-enabling activation is a
deliberate change: update this test together with the deployment docs.
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/roles/managed"
ACTIVATION_HANDLERS = {"Run nho", "Run nhh"}


def _tasks(node):
    """Yield every task mapping, including tasks nested in blocks."""
    if isinstance(node, list):
        for item in node:
            yield from _tasks(item)
    elif isinstance(node, dict):
        yield node
        for key in ("block", "rescue", "always"):
            yield from _tasks(node.get(key))


def test_managed_role_tasks_never_notify_activation_handlers() -> None:
    task_files = sorted((ROLE / "tasks").glob("*.yml"))
    assert task_files
    for path in task_files:
        for task in _tasks(yaml.safe_load(path.read_text(encoding="utf-8"))):
            notify = task.get("notify") or []
            if isinstance(notify, str):
                notify = [notify]
            assert not ACTIVATION_HANDLERS & set(notify), (
                f"{path.relative_to(REPO_ROOT)}: task {task.get('name')!r} notifies "
                f"{sorted(ACTIVATION_HANDLERS & set(notify))}; activation through "
                "the managed role is disabled, use safe-switch"
            )
