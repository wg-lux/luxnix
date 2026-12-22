# LLM configuration

**Schema version:** 1

**Purpose:** Configure one LLM connection for LX-Annotate web, Celery and lx-anonymizer.

## Implementation status

**Runtime options:** implemented

**Shared environment and worker wiring:** implemented

**Validation blocker:** Full host evaluation currently fails at flake.nix:145 with infinite recursion; reported to flake lock owner.

**Option root:** `services.luxnix.lxAnnotateLocal.runtime.llm`

## Options

| Option | Default | Environment variable | Constraints |
| --- | --- | --- | --- |
| `enable` | `true` | `LLM_ENABLED` | Enables inference |
| `provider` | `ollama` | `LLM_PROVIDER` | `ollama` or `vllm` |
| `baseUrl` | http://127.0.0.1:11434 for ollama; http://127.0.0.1:8000 for vllm | `LLM_BASE_URL` | Server root URL |
| `model` | `lx-gemma4-e2b-json` | `LLM_MODEL` | Configured model |
| `timeoutSeconds` | 120 | `LLM_TIMEOUT` | Minimum 1, maximum 120 |
| `caFile` | `null` | `LLM_CA_FILE` | CA file path |
| `clientCertificateFile` | `null` | `LLM_CLIENT_CERT_FILE` | Client certificate path |
| `clientKeyFile` | `null` | `LLM_CLIENT_KEY_FILE` | Private key path |

## Inventory example

```yaml
host_services:
  luxnix.lxAnnotateLocal.runtime.llm.enable: 'true'
  luxnix.lxAnnotateLocal.runtime.llm.provider: '"vllm"'
  luxnix.lxAnnotateLocal.runtime.llm.baseUrl: '"https://llm.internal.example"'
  luxnix.lxAnnotateLocal.runtime.llm.model: '"configured-glm-model"'
  luxnix.lxAnnotateLocal.runtime.llm.caFile: '"/run/secrets/llm-ca"'
  luxnix.lxAnnotateLocal.runtime.llm.clientCertificateFile: '"/run/secrets/llm-client-cert"'
  luxnix.lxAnnotateLocal.runtime.llm.clientKeyFile: '"/run/secrets/llm-client-key"'
```

## Semantics

- Typed runtime.llm settings are authoritative over runtime.extraEnvironment LLM keys.
- Disabled LLM functionality prevents automatic startup of the dedicated LLM worker.
- Only a local default-port Ollama connection adds an Ollama service dependency.
- Enable permits inference; it does not claim that a server or model is ready.
- The application probes the configured model. It does not download or substitute models.
- Use the server root URL without /v1; vllm selects the OpenAI-compatible protocol, including GLM.
- Remote clinical inference requires HTTPS and mTLS; HTTP is limited to literal loopback addresses.
- TLS paths must be readable by the service identity; the private key must remain owner-private.
- Changes require regeneration through Autoconf and the normal deployment workflow, then consumer restarts.
- Inference configuration does not enable training or active learning.

## GPU server modes

The `gpu_server` inventory defaults to inference. To assign a server to
training, merge the following into its `ansible/inventory/host_vars/<host>.yml`.
Remove the override to restore inference.

```yaml
host_roles:
  gpu_server.mode: '"training"'
```

| Policy | Inference | Training |
| --- | --- | --- |
| Automatic LX-Annotate queues | Model prediction and LLM inference | One training job at a time on the configured CUDA device |
| Manual queues | Training | Prediction and LLM inference |
| Training CPU quota | 100% | Up to 400%, subject to the foreground throttle |
| Local Ollama | Two requests, one model, ten-minute keep-alive | One request, unload after use |
| Model preparation | Pull `gemma4:e2b` and create `lx-gemma4-e2b-json` | Skip automatic Ollama model bootstrap and GLM server startup |

Drain active jobs before switching and check pending jobs on the host's local
broker. Starting a worker can consume queued work. The modes do not migrate
jobs between servers or reserve the GPU against manual launches.
Regenerate with Autoconf and follow the deployment guide.
Check for previously running workers and models with `systemctl` and
`nvidia-smi` after switching. For personal HTTPS access see
`docs/lx-annotate-remote-tunnel.md`.

In inference mode the LLM worker waits for the structured extraction alias.
First activation needs model storage and network access. The application uses
CUDA-backed Ollama at `http://127.0.0.1:11434` with cloud features disabled.
The existing server listener and firewall policies still apply. The model
alias is for structured extraction. Evaluate report generation separately.
More simultaneous contexts use more memory. Set
`gpu_server.inferenceParallelism: 1` under `host_roles` if VRAM is tight
and measure before raising it. See [Ollama concurrency](https://docs.ollama.com/faq).

After activation run this synthetic [chat request](https://docs.ollama.com/api/chat)
on the server. It checks for a completed JSON response and prints timings only.

```bash
curl -fsS --max-time 120 http://127.0.0.1:11434/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"model":"lx-gemma4-e2b-json","stream":false,"format":"json","messages":[{"role":"user","content":"Empty document. All values are unknown."}]}' |
  jq -e 'select(.done and (.message.content | fromjson | type == "object")) |
    {load_duration, prompt_eval_count, eval_count, eval_duration}'
```

Compare cold and warm runs with the same input. Track request latency,
queue depth, GPU memory, training throughput and UI latency under concurrent
load. Check actual prediction and LLM jobs separately.

## Verification

### Local report inference on gc-09

The localhost URL alone does not install Ollama. The gc-09 inventory enables
`luxnix.ollama.enable`, CUDA acceleration and model bootstrap, and sets
`luxnix.lxAnnotateLocal.runtime.llmInferenceWorker.mode` to `"always"`.
Its worker requires and starts after
`ollama-create-lx-gemma4-e2b-json.service`, which depends on the base model loader.
The worker starts only after custom model creation succeeds.
The first activation needs network access and time to download the model.

After activation, check `ollama.service` and
`lx-annotate-celery-llm-inference-worker.service` are active, and inspect
`Result` for `ollama-model-loader.service` and
`ollama-create-lx-gemma4-e2b-json.service`. A successful oneshot model unit may
be inactive. Check report job status separately: a running worker does not
prove that a report passed anonymization and identity-integrity checks.

### Entry 1

#### Command

```bash
env -u LD_LIBRARY_PATH -u LD_PRELOAD .devenv/state/venv/bin/pytest -q tests/lx-annotate/test_lx_annotate_llm_configuration.py
```

**Result:** 7 passed; covers option defaults, validation and shared web/worker environment for enabled, disabled and remote configurations.

### Entry 2

#### Command

```bash
devenv tasks run docs:check
```

**Result:** passed

### Entry 3

#### Command

```bash
nixfmt --check modules/nixos/services/lx-annotate-local/config.nix modules/nixos/services/lx-annotate-local/scripts/env.nix
```

**Result:** passed; applied Nix files also pass nix-instantiate --parse.

### Entry 4

#### Command

```bash
./feature-tracking/tracker.py validate
```

**Result:** 11 feature definitions valid.

### Entry 5

#### Command

```bash
./feature-tracking/tracker.py check luxnix_host_configuration_cleanup
```

**Result:** passed

### Entry 6

#### Command

```bash
nix eval --json .#nixosConfigurations --apply builtins.attrNames
```

**Result:** blocked by pre-existing concurrent flake.nix recursion at line 145.

### Entry 7

#### Command

```bash
.devenv/state/venv/bin/pyright
```

**Directory:** `/home/admin/lx-anonymizer`

**Result:** 0 errors and 8 existing warnings.

### Entry 8

#### Command

```bash
.devenv/state/venv/bin/pytest -q -o log_cli=false tests/test_config.py tests/test_llm_configuration.py tests/test_llm_meta_helpers.py tests/test_llm_service_vision_ocr.py tests/test_report_reader_init.py
```

**Directory:** `/home/admin/lx-anonymizer`

**Result:** 56 passed.

### Entry 9

#### Command

```bash
uv sync --extra dev
```

**Directory:** `/home/admin/lx-anonymizer`

**Result:** Canceled large dependency downloads; repeated with --frozen and canceled. Tests used the existing virtualenv. Original uv.lock preserved.

### Entry 10

#### Command

```bash
ruff check on existing llm_extractor.py and llm_service.py
```

**Directory:** `/home/admin/lx-anonymizer`

**Result:** Existing lint debt remains; new connection helper and configuration tests pass Ruff.
