"""Browser handoffs must stay scoped to the reviewed HTTPS origin."""

import pytest

from lx_administration.gui_shares import render_share, render_shortcut


@pytest.mark.parametrize("port", ["", ":443", ":8443", ":65535"])
def test_same_reviewed_origin(port):
    origin = f"https://Review.center.example{port}"
    url = origin.lower() + "/"
    handoff = render_share("center_a-1", origin)
    assert url in handoff and "center_a-1" in handoff and "own Keycloak account" in handoff
    assert render_shortcut("center_a-1", origin + "/") == f"[InternetShortcut]\r\nURL={url}\r\n"


@pytest.mark.parametrize(
    "origin",
    [
        "http://review.example",
        "https://lx-annotate.local/",
        "https://service.localhost",
        "https://localhost",
        "https://127.0.0.1",
        "https://[::1]",
        "https://127.1",
        "https://user@review.example",
        "https://review..example",
        "https://-review.example",
        "https://review.example:0",
        "https://review.example:65536",
        "https://review.example/media",
        "https://review.example/?token=x",
        "https://review.example#anchor",
        "https://review.example\r\nIconFile=other",
    ],
)
def test_reject_unsafe_or_machine_specific_origins(origin):
    for render in (render_share, render_shortcut):
        with pytest.raises(ValueError):
            render("center_a", origin)


@pytest.mark.parametrize("center", ["", "Center", "../other", "center\nURL=other"])
def test_reject_invalid_center_keys(center):
    for render in (render_share, render_shortcut):
        with pytest.raises(ValueError):
            render(center, "https://review.example")
