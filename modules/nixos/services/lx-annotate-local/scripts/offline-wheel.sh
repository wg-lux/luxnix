# Build only inside a fresh Nix output. Console script shebangs embed this path.
set -euo pipefail
export PIP_CONFIG_FILE=/dev/null PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_NO_CACHE_DIR=1 PIP_ONLY_BINARY=:all: PYTHONNOUSERSITE=1
test ! -e "$out"
# Recursive Nix hashes cover link text, not the contents of link targets.
link="$(find "$wheelhouse" -type l -print -quit)"
if [[ ! -d "$wheelhouse" || -n "$link" ]]; then
    echo "Expected a wheelhouse directory without symlinks" >&2
    exit 1
fi
"$python" -m venv "$out"
name="$(basename "$wheel" | sed -E 's/^[a-z0-9]{32}-//')"
cp "$wheel" "$TMPDIR/$name"
run="$out/bin/python"
"$run" "$guard" --wheel "$TMPDIR/$name" --expected-version "$version" \
    --overrides-json "$overrides" --application-constraints "$TMPDIR/application" \
    --override-constraints "$TMPDIR/override" -- --no-index --find-links "$wheelhouse"
"$run" -m pip install --report "$TMPDIR/base.json" --no-index --find-links "$wheelhouse" --constraint "$TMPDIR/application" "$TMPDIR/$name"
reports=("$TMPDIR/base.json")
if (( $# )); then
    "$run" -m pip install --report "$TMPDIR/extra.json" --no-index --find-links "$wheelhouse" --constraint "$TMPDIR/override" \
        --force-reinstall --no-deps "$@"
    reports+=("$TMPDIR/extra.json")
fi
"$run" -I - "${reports[@]}" <<'PYTHON'
import json
import subprocess
import sys
from importlib.metadata import distributions
from pathlib import Path

check = subprocess.run([sys.executable, "-I", "-m", "pip", "check"], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
print(check.stdout, end="")
if check.returncode and (check.returncode != 1 or check.stdout.strip() != "decord 0.6.0 is not supported on this platform"):
    raise SystemExit(1)

providers = {dist.name.lower().replace("_", "-"): dist.version for dist in distributions()}
# A repackaged archive can change its tag to silence the platform warning.
if check.returncode or providers.get("decord") == "0.6.0":
    decord_wheel = next(item for path in map(Path, reversed(sys.argv[1:]))
                        for item in json.loads(path.read_text())["install"]
                        if item["metadata"]["name"].lower() == "decord")
    digest = decord_wheel["download_info"]["archive_info"]["hashes"]["sha256"]
    if digest != "51997f20be8958e23b7c4061ba45d0efcd86bffd5fe81c695d0befee0d442976":
        raise SystemExit("Unrecognized Decord wheel")
    import decord
    if decord.__version__ != "0.6.0" or decord.cpu(0).device_id != 0:
        raise SystemExit("Decord CPU check failed")
    print("Verified Decord 0.6.0 wheel and CPU context")

# pip check cannot detect two distributions overwriting the same native module.
if {"onnxruntime", "onnxruntime-gpu"} <= providers.keys():
    raise SystemExit("Conflicting ONNX Runtime providers: stage only one of onnxruntime and onnxruntime-gpu")

# Match the release's mandatory HLS check without initializing Django.
from endoreg_db.utils.rust_backend import has_native_capability
if not has_native_capability("hls_state_machine", "hls_state_v1"):
    raise SystemExit("Missing native capability: hls_state_machine/hls_state_v1")
PYTHON
static="$("$run" "$checker" --installed)"
ln -s "$static" "$out/staticfiles"
