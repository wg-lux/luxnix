"""Model operations exposed by the LX-Annotate asset and Ollama guides."""

from collections.abc import Mapping
import json
from pathlib import PurePosixPath
import re
from typing import NamedTuple


class Action(NamedTuple):
    title: str
    description: str
    fields: tuple[str, ...] = ()


EXTENSIONS = (".safetensors", ".pt", ".pth")
ASSETS = ("nix", "run", ".#lux-assets", "--")
WEIGHTS = "Weights file on Linux"
PIN_FIELDS = (WEIGHTS, "Model name", "Model version", "Model type", "Label set", "Label set version")
ACTIONS = {
    "status": Action("Check asset status", "Show the last registration service result on the deployed host."),
    "digest": Action(
        "Hash model weights",
        "Compute SHA-256 for a staged file. Compare it with the publisher’s digest.",
        (WEIGHTS,),
    ),
    "pin": Action(
        "Prepare a model inventory entry",
        "Use the exact EndoReg catalogue type and ordered training label set. Review the YAML before deployment.",
        PIN_FIELDS,
    ),
    "apply": Action(
        "Apply all deployed assets",
        "Restart the registration service. This writes all configured models, packages and vocabulary. "
        "Earlier registrations persist if a later one fails. It does not activate models.",
    ),
    "ollama-list": Action("List Ollama models", "List models available on this host’s local Ollama server."),
    "ollama-status": Action(
        "Check Ollama services",
        "Inspect the server, loader, custom model units and inference worker. Successful loaders may be inactive.",
    ),
}


def command(action: str, values: Mapping[str, str]) -> list[str]:
    """Build Linux argv. File checks and registration authorization belong to the target."""
    if action not in ACTIONS:
        raise ValueError("Choose a listed model operation.")
    fields = ACTIONS[action].fields
    if set(fields) != values.keys():
        raise ValueError("Provide exactly the fields for this model operation.")
    for field in fields:
        value = values[field]
        if not value or not value.isprintable() or value != value.strip():
            raise ValueError(f"Enter {field} without control characters or surrounding spaces.")

    if action in {"status", "apply"}:
        return ["lux-assets", action]
    if action == "ollama-list":
        return ["env", "OLLAMA_HOST=127.0.0.1:11434", "ollama", "list"]
    if action == "ollama-status":
        return [
            "systemctl",
            "show",
            "--no-pager",
            "--property=Id,LoadState,ActiveState,Result",
            "ollama.service",
            "ollama-model-loader.service",
            "ollama-create-*.service",
            "lx-annotate-celery-llm-inference-worker.service",
        ]

    args = [values[field] for field in fields]
    path = PurePosixPath(args[0])
    if not path.is_absolute() or ".." in path.parts or path.suffix not in EXTENSIONS or str(path) != args[0]:
        raise ValueError("Enter an absolute Linux path to a .safetensors, .pt or .pth file.")
    if action == "pin":
        # Match runtime.assets.models in options/runtime.nix and the Go helper's 31-bit parsing.
        if any(len(part) > 255 for part in args[1:5]):
            raise ValueError("EndoReg DB model and label metadata must fit in 255 characters.")
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", path.name):
            raise ValueError("Use an inventory-compatible weights filename without spaces.")
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", args[1]):
            raise ValueError("Enter an inventory-compatible model name.")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]*", args[2]):
            raise ValueError("Enter an inventory-compatible model version.")
        if not re.fullmatch(r"[0-9]{1,10}", args[5]) or int(args[5]) >= 2**31:
            raise ValueError("Label set version must be an integer from 0 to 2147483647.")
    return [*ASSETS, action, *args]


class Listing(NamedTuple):
    directory: PurePosixPath
    folders: list[str]
    files: list[str]


def listing(output: str, requested: str) -> Listing:
    """Check helper output before showing remote names in a picker."""
    try:
        data = json.loads(output)
        directory = data["Directory"]
        if not isinstance(directory, str) or not directory.isprintable() or not directory.startswith("/"):
            raise ValueError
        if requested and directory != requested:
            raise ValueError
        for group in ("Folders", "Files"):
            if not isinstance(data[group], list):
                raise ValueError
            for name in data[group]:
                if not isinstance(name, str) or not name.isprintable() or name in {"", ".", ".."} or "/" in name:
                    raise ValueError
                if group == "Files" and PurePosixPath(name).suffix not in EXTENSIONS:
                    raise ValueError
        return Listing(PurePosixPath(directory), data["Folders"], data["Files"])
    except (ValueError, KeyError, TypeError):
        raise ValueError("The weights browser returned an invalid directory listing.") from None
