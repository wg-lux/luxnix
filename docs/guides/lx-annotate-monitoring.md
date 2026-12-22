# LX-Annotate operational timing and monitoring

**Schema version:** 1

**Feature:** `feature-tracking/lx_annotate_operational_monitoring.yaml`

## Browser dashboard for site operators

The LuxNix controller serves a temporary dashboard on its own loopback interface.
Use a trusted personal workstation with a browser, access to the LuxNix inventory
and a personal SSH key. Do not expose the HTTP listener through a public proxy.
All controller-to-site requests use fresh, host-key-verified SSH connections.
Media travels directly from the site to the hub over the existing protected
transfer channel.

### Site setup

Install a matching LX-Annotate release containing the `site_monitor` management
command. In the site's canonical configuration, set
`services.luxnix.lxAnnotateLocal.runtime.monitoring.remoteOperators` to the list
of authorized personal SSH logins. Its empty default disables remote operations.
Use the standard `endoreg-service-user` service identity. Each personal login
must match an active LX-Annotate username with the appropriate Hub Export role
and center membership. Shared logins cannot identify the operator and must not
be enrolled. The generated sudo rules allow only the fixed status and offload
commands. The browser cannot supply a username, shell command, destination,
storage path or retention override.

A sender needs one active site node, one central hub, HTTPS, a valid mTLS
identity and node credentials. Check that Celery Beat, the hub transfer worker
and the maintenance worker are running. The controller checks schedule
configuration but cannot prove a worker is alive. Use the reviewed deployment
workflow before enabling the application on a host.

### Send from the terminal

After [site enrollment](https://github.com/wg-lux/luxnix/blob/main/docs/vault-hub-machine-enrollment.md#enroll-a-configured-site)
and the connectivity check below, run on the trusted controller:

```bash
devenv shell lx-annotate-monitor --user <personal-login> --offload gc-09
```

Use one exact site. The command checks its status, then asks you to type
`offload gc-09` to queue **all eligible videos**, including eligible retries.
Review the site, personal login, address and cleanup policy before confirming.
The LuxNix wizard's **Hub transfers → Send eligible videos** opens this same
terminal command. Neither path accepts a destination override, credentials or
a list of files. The site authorizes the operation again. Only aggregate job
counts return. Check Hub Export for receipts before retrying an uncertain
request. The retention rules in step 4 below apply.

### Operation

1. Confirm the inventory targets, addresses and pinned SSH keys. Run
   `devenv shell check-connectivity <host-or-group>`. The controller uses
   the inventory address and the verified Ed25519 pins in
   `conf/ssh-host-keys/known_hosts`. It ignores personal SSH configuration.
   Load the authorized personal key into your local SSH agent if needed.
   Resolve missing or changed pins through host enrollment before retrying.
   Select a sending site for offload. A storage endpoint or staging host
   does not become a sender by enabling monitoring.
2. Run `devenv shell lx-annotate-monitor --user <personal-login> <host> [<host> ...]`
   from the LuxNix root. Open the printed local URL and enter the session code
   from the same terminal. Keep the code private. Stop the controller with
   Ctrl+C when finished.
3. Review the observation time, free GiB, CPU usage, NVIDIA utilization per
   device, active transfers, failures and cleanup counts. Storage aliases may
   refer to the same filesystem. Never sum them. Unknown readings indicate a
   failed or unsupported probe. **Refresh** requests a new observation.
   **Reachable via SSH** means the controller received site status. The elapsed
   time includes login and sampling. A timeout leaves reachability unknown.
   This check covers the controller-to-site path only. It cannot verify hub
   connectivity or production readiness.

   Updated sites also report aggregate receive and transmit rates across
   non-loopback interfaces over 250 ms. Virtual interfaces can count the same
   traffic twice. Zero means no measured traffic during the sample.
   **High CPU processes** lists up to five visible processes using at least
   50% of one core over half a second. Multithreaded processes can exceed
   100%. Only approved names and numeric PIDs are displayed. Other names
   appear as `other`. Older sites omit both readings.
4. Choose **Send eligible videos** on one site and confirm the named site.
   The site checks authorization again and runs the existing eligibility and
   retry workflow for its own center. A queued count only confirms scheduling.
   Existing jobs retain their recorded cleanup policies. New jobs permit the
   scheduled reaper to remove processed copies after verified hub receipt.
   Originals remain local. The dashboard cannot invoke full file deletion.
5. Refresh to check for completed cleanup and actual free space. If a request
   times out, inspect Hub Export before requesting another transfer. Resolve
   skipped or failed items there, including required reviews and export proof.
   The browser never automatically retries an offload.

Local operators can also use **Hub Export** in LX-Annotate to check resources,
review individual jobs and select their retention policy. The full runtime
diagnostics page remains limited to global administrators.

## Web resilience

**Ownership:** LuxNix wheel wrapper and systemd web unit

### Build gate

**Validator:** `modules/nixos/services/lx-annotate-local/scripts/wheel-static-check.py`

#### Behavior

- Validate the exact selected wheel before its runtime package can build.
- Require the src/main.ts Vite entry point, referenced files, CSS, assets, and resolved static and dynamic imports.
- Reject missing, empty, malformed, or escaping asset references without manufacturing a manifest.

**Limitation:** This asset gate does not replace installed-wheel Django smoke tests or migration compatibility review.

### Startup gate

- Discover the installed distribution through metadata without importing Django or mixing startup logs into the returned directory.
- Validate readable installed assets as the service user before rsync can change the served tree.
- Preserve existing served assets when candidate validation fails; partial copy failures still require repair.

### Process recovery

**Restart:** always

**Restart delay seconds:** 30

**Start rate limit:** disabled

**OOM policy:** stop

#### Behavior

- Unexpected clean exits and process failures retry without a permanent start-limit latch.
- An OOM kill stops the remaining web process group so systemd can restart it.
- Explicit systemctl stop remains effective; this policy does not override operator stops.
- Web uses normal nice, IO priority, and OOM adjustment while retaining configured CPU and memory limits.

#### Limitations

- Failed prerequisite jobs, missing mounts, invalid secrets, and failed migrations still block startup and require diagnosis.
- Restart policy is not application readiness and does not detect a live but hung web master.
- Worker retries and task idempotency are separate application contracts; no active task is killed merely for age.

### Rollout

- Build the runtime package and evaluate the selected host with locked inputs before deployment.
- Review the candidate release against the deployed release and schema before activating through the documented deployment workflow.
- Verify TLS frontend, manifest and referenced asset, authenticated readiness, and five minutes of stable restart count.
- Exercise clean exit and OOM recovery in an isolated service test before claiming runtime failure-injection coverage.

## Ownership

### Application

- Emit typed workflow and task timing with monotonic in-process durations.
- Classify outcomes and phases without sensitive or unbounded metric labels.
- Provide the authenticated admin monitoring snapshot.

### LuxNix

- Generate the immutable monitored service and storage inventory.
- Provide absolute executable paths, thresholds, service isolation, and collection wiring.
- Provision scrape targets, recording rules, alerts, and dashboards after the metric contract is packaged.

### Operator

- Approve remote scrape exposure, retention, alert routes, and production rollout.

## Host contract

**Environment variable:** `LX_ANNOTATE_MONITORING_CONFIG_FILE`

**Schema version:** 1

**Installed path:** `/etc/lx-annotate/monitoring.json`

**Browser supplied paths or units:** prohibited

**Privilege escalation:** prohibited

**Inaccessible systemd metadata:** unknown

### Defaults

**Systemctl timeout seconds:** 3

**Disk warning free percent:** 10

**Disk error free percent:** 5

**Pending warning seconds:** 3600

**Recent failure window seconds:** 86400

### Validation bounds

**Deployment revision:** `null_or_lowercase_hex_7_to_64`

#### Systemctl timeout seconds

- 1
- 5

#### Pending warning seconds

- 60
- 604800

#### Recent failure window seconds

- 60
- 604800

**Service alias:** `lowercase_letters_digits_underscore_dot_dash_max_64`

**Maximum services:** 40

**Maximum storage paths:** 24

**Aliases unique within each collection:** `true`

## Timing contract

### Clocks

**Execution duration:** monotonic

**Cross process queue wait:** `planned_utc_timestamp_with_skew_detection`

**Event:** `workload.timing`

**Metric:** `workload_duration_seconds`

### Instrumented operations

- `pipeline_ingest`
- `video_import`
- `report_import`
- `hls_materialization`
- `frame_full_materialization`
- `frame_range_materialization`
- `celery_task`

### Phases

- total
- `source_materialization`
- `source_validation`
- `encoder_preflight`
- encode
- decode
- `output_validation`
- publication
- `database_state`
- unknown

### Outcomes

- completed
- failed
- retry
- deferred
- reused
- `validation_failed`
- revoked
- unknown

### Allowed labels

- operation
- `task_family`
- phase
- outcome
- queue
- `retry_bucket`

### Prohibited labels

- `video_id`
- `upload_job_id`
- `task_id`
- filename
- path
- hash
- `exception_message`
- user
- center
- `clinical_value`

## Collection

**Current stage:** `contract_and_host_inventory`

### Current log metric

**Event:** `workload.timing`

**Metric name:** `workload_duration_seconds`

**Unit:** seconds

**Transport:** `structured_application_log`

### Planned metrics

- `lx_annotate_task_duration_seconds`
- `lx_annotate_task_queue_wait_seconds`
- `lx_annotate_task_completed_total`
- `lx_annotate_task_active`
- `lx_annotate_queue_depth`
- `lx_annotate_workflow_phase_duration_seconds`
- `lx_annotate_telemetry_last_success_unixtime`

### Infrastructure signals

- `systemd_unit_state`
- `worker_cpu_throttled_seconds`
- `worker_memory_bytes`
- `worker_io_bytes`
- `nvidia_encoder_utilization`
- `nvidia_gpu_memory_bytes`
- `protected_storage_free_bytes`

**Note:** Prometheus scrape exposure remains disabled until the packaged application metric names and labels pass privacy, cardinality, restart, and stale-data tests.

## Alerts

### Planned

- `stuck_task`
- `queue_growth`
- `sustained_cpu_throttling`
- `hls_encoder_failure`
- `worker_unavailable`
- `protected_storage_pressure`
- `telemetry_stale`

## Rollout

**Deployed:** `false`

**Canary:** gc-10

### Prerequisites

- Package the application timing and admin snapshot contracts in the selected wheel.
- Evaluate and build the gc-10 LuxNix generation without activation.
- Review all labels for privacy and bounded cardinality.
- Exercise synthetic success, failure, retry, deferred, cancellation, and stale cases.

### Rollback

- Disable runtime.monitoring and revert the scrape target without changing application data.
- Preserve structured logs needed for incident analysis according to approved retention.
