"""Offline handoffs for an already approved private lx-annotate browser origin."""

import re


def _url(center: str, origin: str) -> str:
    # Match the inventory wizard without importing its Linux controller dependencies.
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", center):
        raise ValueError("Enter the inventory center key, for example center_a.")
    match = re.fullmatch(r"https://([a-zA-Z0-9.-]{1,253})(?::([1-9][0-9]{0,4}))?/?", origin)
    if not match:
        raise ValueError("Enter an HTTPS origin without credentials, paths, query parameters or fragments.")
    host, port = match.groups()
    host = host.lower()
    labels = host.split(".")
    if (
        len(labels) < 2
        or labels[-1] in {"local", "localhost"}
        or not labels[-1][0:1].isalpha()
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        raise ValueError("Use the approved private DNS name, for example review.center.example.")
    if port and int(port) > 65535:
        raise ValueError("Use an HTTPS port from 1 to 65535.")
    return f"https://{host}{':' + port if port else ''}/"


def render_share(center: str, origin: str) -> str:
    """Produce reviewer instructions without publishing a route or granting roles."""
    url = _url(center, origin)
    return (
        f"lx-annotate · {center}\n{url}\n\n"
        "Open this address on an approved desktop connected to the center network. "
        "Stop if the browser reports a certificate warning.\n"
        f"Sign in with your own Keycloak account and confirm the center is {center} before opening media. "
        "If the center differs or access is denied, contact your administrator.\n"
        "Follow the center's download and clipboard policy. Sign out when finished.\n"
    )


def render_shortcut(center: str, origin: str) -> str:
    """Produce an Internet Shortcut containing only the reviewed browser URL."""
    return f"[InternetShortcut]\r\nURL={_url(center, origin)}\r\n"
