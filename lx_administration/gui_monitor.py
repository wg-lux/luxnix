"""Desktop entry points for the controller's existing monitoring workflows."""

import re
import sys


def command(action: str, login: str, hosts: str) -> list[str]:
    """Build a reviewed command. Inventory and the site authorize the actual targets."""
    if action == "connectivity":
        if login or not re.fullmatch(r"[a-z0-9_][a-z0-9_-]*", hosts):
            raise ValueError("Choose one inventory host or group. Connectivity uses the inventory login.")
        return ["devenv", "shell", "check-connectivity", hosts]
    if action not in {"dashboard", "offload"}:
        raise ValueError("Unknown monitoring action.")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*", login) or login in {"root", "endoreg-service-user"}:
        raise ValueError("Enter your personal SSH and LX-Annotate login.")
    sites = re.split(r" *, *| +", hosts.strip(" "))
    if any(not re.fullmatch(r"[a-z0-9][a-z0-9-]*", site) or site == "all" for site in sites):
        raise ValueError("Enter inventory host names separated by commas or spaces.")
    if action == "offload" and len(sites) != 1:
        raise ValueError("Select exactly one inventory host for a transfer.")
    if len(set(sites)) != len(sites):
        raise ValueError("List each inventory host only once.")
    if sys.platform == "darwin":
        # The Devenv shell includes Linux-only packages. Run its controller script directly.
        base = ["uv", "run", "--frozen", "--extra", "controller", "python", "scripts/lx-annotate-monitor.py"]
    elif sys.platform == "linux":
        base = ["devenv", "shell", "lx-annotate-monitor"]
    else:
        raise ValueError("Open the site dashboard on a local Linux or macOS controller.")
    if action == "offload":
        base.append("--offload")
    return [*base, "--user", login, *sites]
