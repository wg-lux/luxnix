"""Build exactly the documented commands without reading or uploading weights."""

import pytest

from lx_administration.gui_models import ACTIONS, PIN_FIELDS, WEIGHTS, command


ARGS = ("/private release/net.safetensors", "net", "1.2+v3", "image classifier", "Bowel classes", "0")


def test_pin_uses_training_metadata_order():
    values = dict(reversed(list(zip(PIN_FIELDS, ARGS, strict=True))))
    assert command("pin", values) == ["nix", "run", ".#lux-assets", "--", "pin", *ARGS]
    assert command("digest", {WEIGHTS: ARGS[0]}) == ["nix", "run", ".#lux-assets", "--", "digest", ARGS[0]]


@pytest.mark.parametrize(
    "index, value",
    [
        (0, "relative.pt"),
        (0, "/model.pkl"),
        (0, "/net.pt/"),
        (0, "/net 1.pt"),
        (1, "-model"),
        (2, "bad version"),
        (3, ""),
        (4, "name\nline"),
        (5, "-1"),
        (5, "2147483648"),
        (5, "0.5"),
    ],
)
def test_bad_pin(index, value):
    with pytest.raises(ValueError):
        command("pin", dict(zip(PIN_FIELDS, ARGS, strict=True)) | {PIN_FIELDS[index]: value})


def test_deployed_host_commands():
    for key in ("status", "apply"):
        assert command(key, {}) == ["lux-assets", key]
    assert "all" in ACTIONS["apply"].description
    assert command("ollama-list", {}) == ["env", "OLLAMA_HOST=127.0.0.1:11434", "ollama", "list"]
    services = command("ollama-status", {})
    assert services[:2] == ["systemctl", "show"]
    assert "ollama-model-loader.service" in services
    for action, fields in [("delete", {}), ("pin", {}), ("apply", {WEIGHTS: ARGS[0]})]:
        with pytest.raises(ValueError):
            command(action, fields)


@pytest.mark.parametrize(
    "reply",
    [
        "not-json",
        '{"Directory":"/other","Files":[],"Folders":[]}',
        '{"Directory":"/dir","Files":["../oops.pt"],"Folders":[]}',
        '{"Directory":"/dir","Files":["other.yml"],"Folders":[]}',
        '{"Directory":"/dir","Files":[],"Folders":[".."]}',
    ],
)
def test_untrusted_listing(reply):
    from lx_administration.gui_models import listing

    with pytest.raises(ValueError, match="invalid directory"):
        listing(reply, "/dir")
