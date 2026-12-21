"""Admin workflows shared by the desktop and local browser front ends."""

from __future__ import annotations

import re
import sys
from typing import NamedTuple

from lx_administration import gui_models, gui_monitor, gui_shares


class Admin(NamedTuple):
    title: str
    description: str
    action: str
    fields: tuple[str, ...]
    checkout: bool = True
    ssh: bool = True


# Keep credential prompts in the enrollment terminal. Neither UI collects secrets.
TRANSFERS = (
    Admin(
        "Open Hub Export",
        "Review individual resources and receipts in LX-Annotate through the operator tunnel.",
        "hub-export",
        ("Site hostname",),
        ssh=False,
    ),
    Admin(
        "Send eligible videos",
        "Review one site and confirm in the terminal. New jobs allow processed-copy cleanup after verified receipt.",
        "offload",
        ("Personal operator login", "Site hostname"),
        ssh=False,
    ),
    Admin(
        "Check transfer services",
        "Inspect the site and gs-02 over pinned SSH. No credentials are changed.",
        "hub-status",
        ("Site hostname",),
    ),
    Admin(
        "Enroll one site",
        "Admin only. Deploy Vault credentials and refresh services on the site and gs-02. Queued work may resume.",
        "hub-enroll",
        ("Site hostname",),
    ),
)
HOSTS = (
    Admin(
        "Monitor hosts",
        "Start the dashboard on this controller. Open the printed local URL and enter "
        "the private session code. Video offload needs a separate confirmation.",
        "dashboard",
        ("Personal operator login", "Inventory hosts (comma or space separated)"),
        ssh=False,
    ),
    Admin(
        "Check connectivity",
        "Check reachability from the controller before opening the dashboard.",
        "connectivity",
        ("Inventory host or group",),
    ),
)
MODELS = tuple(
    Admin(item.title, item.description, key, item.fields, checkout=key in {"digest", "pin"})
    for key, item in gui_models.ACTIONS.items()
)
SHARES = (
    Admin(
        "Create a reviewer share",
        "Use an approved private HTTPS endpoint. This creates instructions and a "
        "browser shortcut without publishing a route or granting roles.",
        "share",
        ("Center key", "Approved HTTPS origin"),
        checkout=False,
        ssh=False,
    ),
    Admin(
        "Open an operator tunnel",
        "Open a dedicated Firefox session on this Linux controller. "
        "Requires authorized SSH access, pinned keys and XWayland. Never share an administrator key.",
        "tunnel",
        ("Inventory host",),
        ssh=False,
    ),
)


class Share(NamedTuple):
    instructions: str
    shortcut: str


def build(task: Admin, values: list[str]) -> list[str] | Share:
    if len(values) != len(task.fields) or not all(v.isprintable() for v in values):
        raise ValueError("Check the required fields and remove control characters.")
    if task.action == "share":
        return Share(gui_shares.render_share(*values), gui_shares.render_shortcut(*values))
    if task.action in {"tunnel", "hub-export"}:
        if sys.platform != "linux":
            raise ValueError("Run the Firefox tunnel on a Linux desktop with XWayland.")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", values[0]):
            raise ValueError("Enter one inventory hostname.")
        page = ["--hub-export"] if task.action == "hub-export" else []
        return ["devenv", "shell", "lx-annotate-tunnel", values[0], *page]
    if task.action in {"hub-status", "hub-enroll"}:
        site = values[0]
        if not re.fullmatch(r"gc-[0-9]+", site):
            raise ValueError("Enter one configured site, for example gc-09.")
        if task.action == "hub-status":
            return ["devenv", "shell", "vault-site-preflight", site, "--status"]
        return ["devenv", "shell", "enroll-reachable-hub-sites", "--site", site, "--ask-sudo-password"]
    if task.action in {"dashboard", "connectivity", "offload"}:
        return gui_monitor.command(task.action, values[0] if len(values) == 2 else "", values[-1])
    return gui_models.command(task.action, dict(zip(task.fields, values, strict=True)))
