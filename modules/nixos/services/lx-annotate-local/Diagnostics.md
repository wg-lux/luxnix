# lx-annotate diagnostics

Run these commands on the target NixOS host. Most commands need `sudo` because
the service runtime, journals, and protected data directories are not world
readable.

The main service is `lx-annotate.service`. It also has the compatibility alias
`lx-annotate-boot.service`.

## Quick overview

```bash
sudo systemctl status lx-annotate.service
sudo systemctl status lx-annotate-boot.service
sudo systemctl list-units 'lx-annotate*'
sudo systemctl list-units 'lx-annotate*' --all
sudo systemctl list-timers 'lx-annotate*' --all
sudo systemctl list-dependencies lx-annotate.service
sudo systemctl list-dependencies --reverse lx-annotate.service
sudo systemctl is-active lx-annotate.service nginx.service redis-lx-annotate.service postgresql.service
sudo systemctl is-failed 'lx-annotate*'
```

Continuous watch:

```bash
watch -n 2 "systemctl --no-pager --plain status lx-annotate.service lx-annotate-celery-worker.service lx-annotate-celery-pipeline-worker.service lx-annotate-celery-ffmpeg-worker.service"
watch -n 5 "systemctl --no-pager --plain list-units 'lx-annotate*'"
watch -n 10 "systemctl --no-pager --plain list-timers 'lx-annotate*' --all"
```

## Logs

```bash
sudo journalctl -u lx-annotate.service -n 200 --no-pager
sudo journalctl -u lx-annotate.service -f
sudo journalctl -u lx-annotate.service --since '1 hour ago'
sudo journalctl -u lx-annotate.service --since today --no-pager
sudo journalctl -u lx-annotate.service -p warning..alert --since '24 hours ago' --no-pager
sudo journalctl -u 'lx-annotate*' --since '1 hour ago' --no-pager
sudo journalctl -u 'lx-annotate*' -p warning..alert --since '24 hours ago' --no-pager
```

Follow the application, nginx, Redis, and PostgreSQL together:

```bash
sudo journalctl -f \
  -u lx-annotate.service \
  -u nginx.service \
  -u redis-lx-annotate.service \
  -u postgresql.service
```

Boot-scoped logs:

```bash
sudo journalctl -b -u lx-annotate.service --no-pager
sudo journalctl -b -u 'lx-annotate*' --no-pager
sudo journalctl -b -u nginx.service -u redis-lx-annotate.service -u postgresql.service --no-pager
```

## Startup chain

After a container-to-boot-LUKS migration, dependency waits for
`/dev/mapper/luxnix-secrets` or `luxnix-app-storage` indicate retained native mount
units or drop-ins, even when the generated configuration no longer declares
containers. Follow the [legacy override review](../../../../docs/boot-storage-migration.md#legacy-mount-overrides);
preserve backups and encrypted-root guards rather than recreating the containers.

If wheel preparation reports `category=resolver_error` and pip fails in
`load_verify_locations` with `FileNotFoundError`, inspect the virtualenv's
`certifi/cacert.pem` and `pip/_vendor/certifi/cacert.pem` links. A collected
Nix-store CA bundle can break pip before its request-level CA environment is
applied. The wheel-preparation unit repairs dangling store links to the configured
system CA bundle before resolving and after installing packages. Keep TLS
verification enabled; do not use `--trusted-host` or remove package-version guards.

The startup-critical LX-Annotate units log to the `lx-annotate` journal
namespace. Read it as a single boot-ordered stream to find the first unit that
failed or delayed startup:

```bash
sudo journalctl --namespace=lx-annotate -b --no-pager
sudo journalctl --namespace=lx-annotate -b -p warning..alert --no-pager
sudo journalctl --namespace=lx-annotate -f
```

```bash
sudo systemctl status lx-annotate-runtime-env.service
sudo systemctl status lx-annotate-wheel-runtime.service
sudo systemctl status lx-annotate-migrate.service
sudo systemctl status lx-annotate-load-base-data.service
sudo systemctl status lx-annotate-master-key-check.service
sudo systemctl status lx-annotate.service
```



```bash
sudo journalctl -u lx-annotate-runtime-env.service -n 200 --no-pager
sudo journalctl -u lx-annotate-wheel-runtime.service -n 200 --no-pager
sudo journalctl -u lx-annotate-migrate.service -n 200 --no-pager
sudo journalctl -u lx-annotate-load-base-data.service -n 200 --no-pager
sudo journalctl -u lx-annotate-master-key-check.service -n 200 --no-pager
```

Manually rerun one-shot checks:

```bash
sudo systemctl restart lx-annotate-runtime-env.service
sudo systemctl restart lx-annotate-wheel-runtime.service
sudo systemctl restart lx-annotate-migrate.service
sudo systemctl restart lx-annotate-master-key-check.service
sudo systemctl restart lx-annotate-terminology-bootstrap.service
sudo systemctl start lx-annotate-acceptance.service
sudo journalctl -u lx-annotate-acceptance.service -n 200 --no-pager
```

In wheel mode, `lx-annotate-wheel-runtime.service` is the only startup unit
permitted to install or upgrade packages in the shared virtual environment.
Wheel preparation, migrations and base-data loading remain active after a
successful run, so they run once per generation. Timer- and path-triggered
units therefore do not repeat them on every trigger. Migration, web, worker,
and maintenance entrypoints still validate the prepared runtime and fail closed
if its release stamp is absent or stale. Because `start` does not rerun an
active unit, use `restart` to repeat a preparation step. If package installation
fails, repair and restart the wheel-runtime unit before retrying
`lx-annotate-migrate.service`; do not run `pip` concurrently with application
units.

### Start gates and non-blocking preparation

Only these units are hard start gates (`Requires=`) for `lx-annotate.service`,
Celery beat and the always-on Celery workers: encrypted storage and managed
secrets, `lx-annotate-runtime-env`, the wheel runtime, `lx-dtypes-kb-bootstrap`
(web and migrations), `lx-annotate-migrate` (through the key gate) and
`lx-annotate-master-key-check`. A failure there keeps the application down on
purpose: it would otherwise run on an unmigrated schema or an unverified key.

The file mover, watcher, SAP importer and other runtime services use the
reference rows already present in the database. Catalogue reconciliation is
an explicit maintenance job after migrations. Its failures stay visible on
its unit. To reconcile a fresh installation or a reviewed catalogue upgrade,
run the unit explicitly:

```bash
sudo systemctl start lx-annotate-load-base-data.service
sudo journalctl --namespace=lx-annotate -b -u lx-annotate-load-base-data.service --no-pager
```

### Start retry after a failed boot dependency

systemd does not re-queue a start job that was cancelled with `Dependency
failed`. When Vault or encrypted storage becomes reachable only after boot,
the preparation chain recovers but `lx-annotate.service` and the always-on
Celery units would stay `inactive` and nginx would answer 502.
`lx-annotate-start-retry.timer` runs three minutes after boot and then every
five minutes and queues an ordinary `systemctl start` for each of those units
that is `inactive`. On hosts with the hub transfer API enabled it also retries
inactive `nginx.service`, whose certificate and revocation-list checks run
through its existing dependencies. All `Requires=` gates still apply, so a unit whose
prerequisites are unmet stays down. Units in state `failed` are not touched,
and the retry is skipped while a NixOS activation holds the switch lock.

```bash
systemctl list-timers lx-annotate-start-retry.timer
sudo journalctl -u lx-annotate-start-retry.service -b --no-pager
```

Before deliberately stopping the web service, a worker, or hub nginx for maintenance, stop
the timer and wait for the stop command to finish. This also stops the running
retry service. Retry starts use `--job-mode=fail` so they cannot replace queued
stop jobs. A conflict ends that sweep and is visible in the service journal.
Stop the application units after the timer, since previously submitted starts
can still be pending. Restart the timer when maintenance is complete.

```bash
sudo systemctl stop lx-annotate-start-retry.timer
# Stop the affected units and perform maintenance here.
sudo systemctl start lx-annotate-start-retry.timer
```

#### Offline dependency rehearsal

On a Linux development machine with a delegated systemd user session, run
the following from the repository root as an unprivileged user.

```bash
LX_TEST_USER_SYSTEMD=1 python -m pytest -q tests/lx-annotate/test_lx_annotate_nix_eval_contract.py \
  -k 'retry_in_private_manager or retry_respects_maintenance_stops'
```

This runs the evaluated site retry loop against temporary units in a private
manager. File checks stand in for mount and secret readiness. The accelerated
timer exercises dependency failure, recovery, maintenance stop and resumption.
It does not mount disks, read secrets or start application processes.

Set `units` to an already built NixOS system-units directory for a profile with
managed secrets and encrypted storage. Run in Bash. Only the temporary unit
search path sees the masks. The verifier constructs jobs without starting them.

```bash
(
  set -eu
  scratch=$(mktemp -d)
  trap 'rm -rf -- "$scratch"' EXIT
  export SYSTEMD_UNIT_PATH="$scratch:${units:?set units to the built system-units directory}"
  verify() { systemd-analyze --generators=no --man=no verify "$@"; }
  verify "$units/lx-annotate-start-retry.timer" "$units/lx-annotate-start-retry.service"
  for app in lx-annotate lx-annotate-celery-pipeline-worker; do
    target="$scratch/$app.service"
    cp "$units/$app.service" "$target"
    for gate in managed-secrets-setup.service "luxnix-storage-check-$app.service"; do
      ln -s /dev/null "$scratch/$gate"
      if LC_ALL=C verify "$target" 2>"$scratch/errors"; then
        echo "Unexpected start with $gate unavailable" >&2
        exit 1
      fi
      grep -F "Unit $gate is masked" "$scratch/errors"
      unlink "$scratch/$gate"
      verify "$target"
    done
  done
)
```

In an isolated guest, also delay the encrypted mount and secrets in separate
boots. Confirm the application stays inactive until the dependency is restored,
then record its invocation ID across two retry intervals. It must start once.
Stop the timer and application in the order above. Check that both stay
inactive for two intervals, then restart the timer and confirm recovery.

### Switch lifecycle

A complete unit file in `/run/systemd/system.control` or
`/etc/systemd/system.control` takes precedence over the generated NixOS unit.
This can leave the web service, workers, or master-key check pointing at an
older wheel after the runtime has upgraded. The downgrade guard then stops
startup. LuxNix checks for these files before switching and reports each
conflicting path. When staging a boot, the check covers persistent overrides.

Compare the loaded and generated unit paths without printing their environment:

```bash
systemctl show lx-annotate.service lx-annotate-master-key-check.service \
  -p Id -p FragmentPath -p DropInPaths
readlink -f /etc/systemd/system/lx-annotate{,-master-key-check}.service
```

An authorized operator should archive the reported complete unit overrides
outside systemd's search paths, keeping any intended settings in LuxNix.
After `sudo systemctl daemon-reload`, check that the generated fragments are
loaded, then rerun the reviewed switch or follow the startup sequence above.
Keep resource-control drop-ins used by the service throttles.

The startup-preparation units `lx-annotate-runtime-env`,
`lx-annotate-wheel-runtime`, `lx-annotate-migrate`,
`lx-annotate-master-key-check`,
`lx-dtypes-kb-bootstrap`, `lx-annotate-hub-node-provisioning` and
`lx-annotate-hub-envelope-key-preflight` use `stopIfChanged = false`. A NixOS
switch restarts them after `daemon-reload` instead of stopping them before
activation. Otherwise, while the switch waits for the web service and workers
to stop, a timer or path trigger can queue preparation from the outgoing
generation. That run fails the new release check, and every start job the
switch merged into it fails with `dependency`, leaving the web service down
after the switch. The restart propagates through `Requires=`, so application
units stop before the new wheel is installed and start again afterwards.

Triggered jobs that fire during the stop phase still run from the outgoing
generation against the outgoing wheel, and the post-reload restart stops them.
If a switch was interrupted after reloading, entrypoints report
"wheel runtime is not prepared"; rerun the switch or restart the
wheel-runtime unit as shown below.

The package-provided `lx-dtypes-kb-bootstrap.service` must also require and
follow wheel preparation. If an interrupted upgrade leaves it failed with
"wheel runtime is not prepared", an authorized operator can recover in order:

```bash
sudo systemctl restart lx-annotate-wheel-runtime.service &&
sudo systemctl start lx-dtypes-kb-bootstrap.service &&
sudo systemctl start lx-annotate.service
```

This retains runtime validation and strict terminology provisioning. Do not
disable the bootstrap dependency or delete the release stamp to bypass it.

If `luxnix-vault-issue-hub-client-certificate.service` reports a generic
`vault-error`, verify that its generated `PATH` contains both `vault` and `jq`.
The fresh-authentication helper uses these commands by name; a missing binary
is not evidence that the AppRole credentials need rotation. The Vault module
declares both runtime dependencies. Continue with the
[Vault enrollment runbook](../../../../docs/vault-hub-machine-enrollment.md)
if authentication still fails after correcting the service environment.

If the initial Django migration fails, `lx-annotate-migrate.service` runs
the `repair_legacy_migration_history` command through Django's migration-safe
shell entrypoint and retries the migration. The shell entrypoint avoids the
normal runtime schema gate, which an incomplete legacy schema cannot pass. The
repair is additive and records only the reviewed canonical prefix for a
recognized legacy leaf. An unrecognized history or unrelated migration failure
still fails the unit. Inspect the automatic repair result with:

```bash
sudo journalctl -u lx-annotate-migrate.service -b --no-pager \
  | grep lx_annotate.legacy_migration_history_repair
```

If automatic terminology provisioning warns, inspect the packaged data and
registry without copying data from a checkout:

```bash
sudo -u endoreg-service-user find \
  /var/endoreg-service-user/lx-annotate-wheel/.venv/lib/python3.12/site-packages/lx_dtypes/data \
  -maxdepth 2 -name config.yaml -print
sudo -u endoreg-service-user \
  /var/endoreg-service-user/lx-annotate-wheel/.venv/bin/lx-dtypes-kb-registry \
  show /var/lib/lx-annotate/data/terminology/registry.json
```

Do not replace an existing registry during diagnostics. An authorized user can
import and activate a different validated bundle after startup.

## Web and nginx

Default local Django port: `8117`. Default public vhost: `lx-annotate.local`.

```bash
sudo systemctl status nginx.service lx-annotate.service
sudo nginx -t
sudo journalctl -u nginx.service -n 200 --no-pager
sudo journalctl -u nginx.service -f
ss -ltnp | grep -E ':(443|80|8117)\b'
curl --fail --silent --show-error http://127.0.0.1:8117/ >/dev/null
curl --fail --silent --show-error --cacert /run/lx-annotate-ssl/lx-annotate-selfsigned.crt --resolve lx-annotate.local:443:127.0.0.1 https://lx-annotate.local/ >/dev/null
curl --fail --silent --show-error --cacert /run/lx-annotate-ssl/lx-annotate-selfsigned.crt --resolve lx-annotate.local:443:127.0.0.1 https://lx-annotate.local/static/.vite/manifest.json >/dev/null
```

Inspect nginx's generated vhost:

```bash
sudo nginx -T | sed -n '/server_name lx-annotate.local/,/^[[:space:]]*}/p'
sudo systemctl cat nginx.service
sudo systemctl show nginx.service -p ActiveState -p SubState -p MainPID -p FragmentPath
```

## Celery workers

The service defines these worker units:

- `lx-annotate-celery-worker.service`: `maintenance,default`
- `lx-annotate-celery-pipeline-worker.service`: `pipeline`
- `lx-annotate-celery-ffmpeg-worker.service`: `ffmpeg_media`
- `lx-annotate-celery-inference-worker.service`: `inference`
- `lx-annotate-celery-training-worker.service`: `model_training`
- `lx-annotate-celery-llm-inference-worker.service`: `llm_inference`

```bash
sudo systemctl status \
  lx-annotate-celery-worker.service \
  lx-annotate-celery-pipeline-worker.service \
  lx-annotate-celery-ffmpeg-worker.service \
  lx-annotate-celery-inference-worker.service \
  lx-annotate-celery-training-worker.service \
  lx-annotate-celery-llm-inference-worker.service
```

```bash
sudo journalctl -u lx-annotate-celery-worker.service -n 200 --no-pager
sudo journalctl -u lx-annotate-celery-pipeline-worker.service -n 200 --no-pager
sudo journalctl -u lx-annotate-celery-ffmpeg-worker.service -n 200 --no-pager
sudo journalctl -u lx-annotate-celery-inference-worker.service -n 200 --no-pager
sudo journalctl -u lx-annotate-celery-training-worker.service -n 200 --no-pager
sudo journalctl -u lx-annotate-celery-llm-inference-worker.service -n 200 --no-pager
```

Resource and cgroup monitoring:

```bash
systemd-cgtop
systemd-cgtop /system.slice/lx-annotate.service
sudo systemctl show lx-annotate.service -p MemoryCurrent -p MemoryHigh -p MemoryMax -p CPUUsageNSec -p CPUQuotaPerSecUSec -p TasksCurrent
sudo systemctl show lx-annotate-celery-worker.service -p MemoryCurrent -p MemoryHigh -p MemoryMax -p CPUUsageNSec -p CPUQuotaPerSecUSec -p TasksCurrent
sudo systemctl show lx-annotate-celery-ffmpeg-worker.service -p MemoryCurrent -p MemoryHigh -p MemoryMax -p CPUUsageNSec -p CPUQuotaPerSecUSec -p IOWeight -p TasksCurrent
ps -eo pid,ppid,user,stat,pcpu,pmem,etime,cmd | grep -E 'lx-annotate|celery|uvicorn|gunicorn' | grep -v grep
```

API request throttling (the default):

```bash
sudo systemctl status lx-annotate-request-throttle.socket lx-annotate-request-throttle.service
sudo systemctl show lx-annotate-background.slice -p CPUQuotaPerSecUSec -p CPUWeight -p IOWeight
sudo systemctl show lx-annotate-celery-ffmpeg-worker.service -p Slice
sudo systemctl show lx-annotate.service postgresql.service -p Slice
sudo journalctl --namespace=lx-annotate -u lx-annotate-request-throttle.service -n 100 --no-pager
```

Use the configured journal namespace from the host profile if it differs. During
an ordinary authorized frontend API request, the background slice should have the
configured quota (default 50%, or 500 ms per second). After all API responses close and the default
ten-second buffer expires, the aggregate quota returns to half the available
CPUs, capped at four with default settings. Check the controller's
`/run/lx-annotate-request-throttle/foreground` marker while playing video.
It should disappear after quiet time. Individual worker limits still apply. Repeated frontend polling
can keep the lower profile active. Streaming responses hold priority until they
finish or disconnect. Nginx media delivery after application handoff does not.
The web and database services must stay outside `lx-annotate-background.slice`.

An API response `503 request_resources_unavailable` indicates failed admission:
check the socket, controller journal, service-user permissions on the root-owned
`/run/lx-annotate-request-throttle/activity.lock`, and the packaged middleware.
Do not remove or recreate that file with running requests. A controller restart
retains active reservations through kernel locks. CPU/I/O limits do not directly
throttle existing GPU kernels or external inference servers. See the README and
feature criterion `frontend_request_throttle` for the contract and evidence.

Legacy FFmpeg stream throttling, only when explicitly enabled instead of API throttling:

```bash
sudo systemctl status lx-annotate-ffmpeg-stream-throttle.service
sudo systemctl status lx-annotate-ffmpeg-stream-throttle.timer
sudo journalctl -u lx-annotate-ffmpeg-stream-throttle.service -n 200 --no-pager
sudo systemctl start lx-annotate-ffmpeg-stream-throttle.service
sudo cat /run/lx-annotate/ffmpeg-stream-throttle.state
```

## Redis broker

Local Redis is `redis-lx-annotate.service` on `127.0.0.1:6379` unless an
external broker is configured.

```bash
sudo systemctl status redis-lx-annotate.service
sudo journalctl -u redis-lx-annotate.service -n 200 --no-pager
redis-cli -h 127.0.0.1 -p 6379 PING
redis-cli -h 127.0.0.1 -p 6379 INFO server
redis-cli -h 127.0.0.1 -p 6379 INFO persistence
redis-cli -h 127.0.0.1 -p 6379 INFO memory
redis-cli -h 127.0.0.1 -p 6379 INFO clients
redis-cli -h 127.0.0.1 -p 6379 INFO stats
redis-cli -h 127.0.0.1 -p 6379 LLEN default
redis-cli -h 127.0.0.1 -p 6379 LLEN maintenance
redis-cli -h 127.0.0.1 -p 6379 LLEN pipeline
redis-cli -h 127.0.0.1 -p 6379 LLEN ffmpeg_media
redis-cli -h 127.0.0.1 -p 6379 LLEN inference
redis-cli -h 127.0.0.1 -p 6379 LLEN model_training
redis-cli -h 127.0.0.1 -p 6379 LLEN llm_inference
redis-cli -h 127.0.0.1 -p 6379 KEYS '*unacked*'
```

Queue watch:

```bash
watch -n 5 "redis-cli -h 127.0.0.1 -p 6379 LLEN default; redis-cli -h 127.0.0.1 -p 6379 LLEN pipeline; redis-cli -h 127.0.0.1 -p 6379 LLEN ffmpeg_media; redis-cli -h 127.0.0.1 -p 6379 LLEN inference; redis-cli -h 127.0.0.1 -p 6379 LLEN model_training; redis-cli -h 127.0.0.1 -p 6379 LLEN llm_inference"
```

## Celery broker settings warnings

`endoreg_db.W001` is emitted by the Django system check
`endoreg_db.checks.check_celery_runtime_configuration`. It means Django loaded
settings with an empty `settings.CELERY_BROKER_URL` while one or more
Celery-backed job modes are enabled. It is not a systemd warning.

LuxNix exports `CELERY_BROKER_URL` into the generated unit environment and
`/var/lib/lx-annotate/.env.systemd`. If systemd shows the value but Django still
emits `endoreg_db.W001`, inspect the lx-annotate settings module: the setting
must be present as `settings.CELERY_BROKER_URL`, not only in `os.environ`.

```bash
sudo systemctl cat lx-annotate-ffmpeg-stream-throttle.service | grep CELERY_BROKER_URL
sudo grep '^CELERY_BROKER_URL=' /var/lib/lx-annotate/.env.systemd
sudo systemctl show lx-annotate-ffmpeg-stream-throttle.service -p Environment | tr ' ' '\n' | grep CELERY_BROKER_URL
sudo -u endoreg-service-user bash -lc 'set -a; . /var/lib/lx-annotate/.env.systemd; set +a; python - <<'"'"'PY'"'"'
import os
url = os.environ.get("CELERY_BROKER_URL", "")
print(f"env CELERY_BROKER_URL set={bool(url)} scheme={url.split(':', 1)[0] if url else ''}")
PY'
sudo -u endoreg-service-user bash -lc 'set -a; . /var/lib/lx-annotate/.env.systemd; set +a; /var/endoreg-service-user/lx-annotate-wheel/.venv/bin/python - <<'"'"'PY'"'"'
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "lx_annotate.settings.settings_prod")
import django
django.setup()
from django.conf import settings
url = getattr(settings, "CELERY_BROKER_URL", "")
print(f"settings.CELERY_BROKER_URL set={bool(url)} scheme={url.split(':', 1)[0] if url else ''}")
PY'
```

## PostgreSQL

Default lx-annotate database connection uses local PostgreSQL on port `5433`.

```bash
sudo systemctl status postgresql.service postgres-endoreg-setup.service
sudo journalctl -u postgresql.service -n 200 --no-pager
sudo journalctl -u postgres-endoreg-setup.service -n 200 --no-pager
pg_isready -h 127.0.0.1 -p 5433
sudo -u postgres psql -p 5433 -c '\l'
sudo -u postgres psql -p 5433 -c '\du'
sudo -u postgres psql -p 5433 -d endoregDbLocal -c 'select now();'
sudo -u postgres psql -p 5433 -d endoregDbLocal -c "select pid, usename, application_name, client_addr, state, wait_event_type, wait_event, now() - query_start as age, left(query, 160) as query from pg_stat_activity order by query_start nulls last;"
sudo -u postgres psql -p 5433 -d endoregDbLocal -c "select relname, n_live_tup, n_dead_tup, last_vacuum, last_autovacuum, last_analyze, last_autoanalyze from pg_stat_user_tables order by n_dead_tup desc limit 20;"
```

### Repeated endoreg_db introspection failures

The following critical identifiers mean that Django could not inspect the live
database:

- `lx_annotate.endoreg_db_schema_introspection_failed`
- `lx_annotate.endoreg_db_constraint_introspection_failed`

They do not, by themselves, mean that the installed `endoreg_db` package or its
feature tracker is out of sync. The checker queries each required table and
constraint separately, so one connection or permission problem can produce
many copies of these messages.

LuxNix handles the database boundary through one shared environment contract:

- `scripts/env.nix` renders the selected `database.*` options, including
  `database.sslMode`, into `DJANGO_DB_*`
- `lx-annotate-runtime-env.service` writes those values to
  `/var/lib/lx-annotate/.env.systemd`
- the password remains file-backed in the application configuration directory
- `lx-annotate-migrate.service` runs before base-data loading, the master-key
  check, and the web service
- local PostgreSQL and its setup unit are ordered before application units when
  `database.ownership = "local"`

First inspect non-secret connection metadata and confirm that the service user
can read the password file:

```bash
sudo sed -n -E '/^DJANGO_DB_(ENGINE|NAME|USER|HOST|PORT|SSLMODE|PASSWORD_FILE)=/p' \
  /var/lib/lx-annotate/.env.systemd
sudo -u endoreg-service-user bash -c '
  set -a
  . /var/lib/lx-annotate/.env.systemd
  set +a
  test -n "$DJANGO_DB_PASSWORD_FILE"
  test -r "$DJANGO_DB_PASSWORD_FILE"
  test -s "$DJANGO_DB_PASSWORD_FILE"
  printf "database password file is readable and non-empty\n"
'
```

Then find the first failed unit in the ordered startup chain:

```bash
sudo systemctl status \
  postgresql.service \
  postgres-endoreg-setup.service \
  lx-annotate-runtime-env.service \
  lx-annotate-migrate.service \
  lx-annotate-master-key-check.service \
  lx-annotate.service
sudo journalctl --namespace=lx-annotate -b -p warning..alert --no-pager
sudo journalctl -u postgresql.service -u postgres-endoreg-setup.service -b --no-pager
sudo journalctl -u lx-annotate-migrate.service -b --no-pager
```

Use the underlying database error from the migration or PostgreSQL journal to
classify the failure:

- `server does not support SSL, but SSL was required`: the configured
  `DJANGO_DB_SSLMODE` does not match the endpoint's TLS capability
- `password authentication failed`: the provisioned database password and the
  application password file disagree
- connection refused or timeout: host, port, listener, firewall, or unit
  ordering is wrong
- permission denied while reading schema metadata or tables: the application
  database role lacks the required query or introspection permissions
- a specific missing-table, missing-column, missing-constraint, or
  constraint-violation identifier: connectivity works and the live schema or
  data is genuinely behind the deployed migration contract

For the module's local PostgreSQL topology, the default SSL mode is `prefer`,
which can connect to the local non-TLS listener. For an external PostgreSQL
host, configure fail-closed TLS and its trust material explicitly; do not use
the fallback behavior of `prefer` across a node-to-node network. The module
exports the chosen mode but does not currently enforce a secure external value.

After correcting environment, TLS, credentials, or permissions, rerun the
ordered gates instead of invoking Django from an unrelated checkout shell:

```bash
sudo systemctl restart lx-annotate-runtime-env.service
sudo systemctl restart lx-annotate-migrate.service
sudo systemctl restart lx-annotate-master-key-check.service
sudo systemctl restart lx-annotate.service
sudo systemctl start lx-annotate-acceptance.service
sudo journalctl -u lx-annotate-acceptance.service -n 200 --no-pager
```

`lx-annotate-acceptance.service` is the final host-level check.

## Intake and file triggers

On the selected host, check the encrypted mount and master-key gate first.
Inspect service results without printing intake filenames or patient data.

```bash
systemctl show lx-annotate-master-key-check.service lx-annotate-filewatcher.service lx-annotate-sap-import.service -p Id -p Result -p ExecMainExitTimestamp
systemctl list-timers lx-annotate-filewatcher.timer lx-annotate-sap-import.timer
systemctl show lx-annotate-filewatcher.path lx-annotate-sap-import.path -p ActiveState -p Triggers
```

With approval to process **all pending files**, use the packaged units.
For SAP ZIP drops run the converter first. Skip that command for ordinary
video, report and preanonymized intake.

```bash
sudo systemctl start lx-annotate-sap-import.service
sudo systemctl start lx-annotate-filewatcher.service
```

The converter continues through the batch and fails the unit if any conversion
failed. Review the protected `sap_import_failed` directory under the configured
import root before resubmitting. Unsettled files stay in place for the retry
timer. A completed watcher scan does not establish downstream job completion.
Inspect individual application logs only in a private session.

```bash
sudo journalctl --namespace=lx-annotate -b -u lx-annotate-filewatcher.service -u lx-annotate-sap-import.service -n 50 --no-pager
```

If the desktop mover is enabled, check `systemctl show move-my-files.service -p Result -p ExecMainExitTimestamp` before retrying the watcher.

## Storage and encrypted data

```bash
sudo systemctl list-units 'luxnix-storage-*'
sudo journalctl -u 'luxnix-storage-*' -n 200 --no-pager
findmnt /var/lib/lx-annotate/data
findmnt -T /var/lib/lx-annotate/data
df -h /var/lib/lx-annotate /var/lib/lx-annotate/data
sudo du -xh --max-depth=1 /var/lib/lx-annotate/data | sort -h
sudo du -xh --max-depth=1 /var/lib/lx-annotate/data/storage | sort -h
sudo du -xh --max-depth=1 /var/lib/lx-annotate/data/storage/streamable_videos 2>/dev/null | sort -h
sudo find /var/lib/lx-annotate/data -xdev -type f -printf '%s %p\n' | sort -nr | head -50
sudo find /var/lib/lx-annotate/data -xdev -type f -mtime -1 -printf '%TY-%Tm-%Td %TH:%TM %s %p\n' | sort
```

Runtime and wheel installation state:

```bash
sudo ls -la /var/lib/lx-annotate
sudo ls -la /var/lib/lx-annotate/data
sudo ls -la /var/lib/lx-annotate/staticfiles/.vite
sudo cat /var/lib/lx-annotate/.wheel-install.sha256
sudo test -x /var/endoreg-service-user/lx-annotate-wheel/.venv/bin/python && sudo /var/endoreg-service-user/lx-annotate-wheel/.venv/bin/python --version
```

Do not print `/var/lib/lx-annotate/.env.systemd`; it contains sensitive runtime
configuration. Use these instead:

```bash
sudo test -r /var/lib/lx-annotate/.env.systemd && echo readable
sudo stat -c '%A %U:%G %n' /var/lib/lx-annotate/.env.systemd /var/lib/lx-annotate/data/.env.systemd
sudo systemctl show lx-annotate.service -p EnvironmentFiles -p User -p Group -p SupplementaryGroups -p WorkingDirectory
```

### HLS

For your NixOS/LuxNix deployment, **start with `lx-annotate-celery-ffmpeg-worker.service`**—that is the worker executing HLS generation. Your repository’s diagnostics use the **`lx-annotate` journal namespace**, which is important: ordinary `journalctl -u …` can miss those logs.

### 1. Follow HLS generation live

Run this on the server doing the encoding:

```bash
sudo journalctl \
  --namespace=+lx-annotate \
  -u lx-annotate-celery-ffmpeg-worker.service \
  -n 100 \
  -f \
  -o short-iso
```

This shows the last 100 entries and follows new ones. The `+` in `--namespace=+lx-annotate` includes both the application namespace and the default journal, so systemd lifecycle messages are included too. Press **Ctrl+C** to stop following. 

### 2. Include dispatch and backfill logs

Your repository distinguishes between the **worker that executes generation**, the **automatic backfill dispatcher**, and the **manual materialization dispatcher**. The dispatchers enqueue work on `ffmpeg_media`; their completion is not the completion of encoding.

Watch all three together:

```bash
sudo journalctl \
  --namespace=+lx-annotate \
  -u lx-annotate-celery-ffmpeg-worker.service \
  -u lx-annotate-hls-backfill.service \
  -u lx-annotate-hls-materialization.service \
  -n 200 \
  -f \
  -o short-iso
```

**This is the command I would use first to investigate why generation is not progressing.**

### 3. Read recent logs without following

For the worker’s full output over the last two hours:

```bash
sudo journalctl \
  --namespace=+lx-annotate \
  -u lx-annotate-celery-ffmpeg-worker.service \
  --since "2 hours ago" \
  --no-pager \
  -o short-iso
```

To search across lx-annotate services for HLS activity and errors:

```bash
sudo journalctl \
  --namespace=+lx-annotate \
  -u 'lx-annotate*' \
  --since "2 hours ago" \
  --grep='hls|ffmpeg|video_hls_materialization|error|failed|traceback' \
  --case-sensitive=no \
  --no-pager \
  -o short-iso
```

The second command filters **individual journal messages**. Use the unfiltered worker output when you need surrounding context or complete traceback details.

### 4. Check the deployed service and logging configuration

These commands let you verify the names and namespace on the actual server rather than relying only on repository documentation: ([man7.org][2])

```bash
# Discover loaded lx-annotate services, including inactive ones.
systemctl list-units --all --type=service 'lx-annotate*' --no-pager

# Check worker health and the configured logging destination.
systemctl show lx-annotate-celery-ffmpeg-worker.service \
  -p LoadState \
  -p ActiveState \
  -p SubState \
  -p LogNamespace \
  -p StandardOutput \
  -p StandardError
```

When the namespace differs or you get no entries, search **all journal namespaces**:

```bash
sudo journalctl \
  --namespace='*' \
  -u lx-annotate-celery-ffmpeg-worker.service \
  -n 200 \
  --no-pager \
  -o short-iso
```

`--namespace='*'` reads all namespaces, including the default one. ([man7.org][1])


## Django checks

The production environment is supplied by systemd. Prefer the acceptance unit
for a faithful check:

```bash
sudo systemctl start lx-annotate-acceptance.service
sudo journalctl -u lx-annotate-acceptance.service -n 200 --no-pager
```

Inspect service command lines and generated unit configuration:

```bash
sudo systemctl cat lx-annotate.service
sudo systemctl cat lx-annotate-migrate.service
sudo systemctl cat lx-annotate-master-key-check.service
sudo systemctl show lx-annotate.service -p ExecStart -p EnvironmentFiles -p WorkingDirectory -p User -p Group -p ReadWritePaths
```

## Manual jobs

```bash
sudo systemctl start lx-annotate-export-frames.service
sudo journalctl -u lx-annotate-export-frames.service -n 200 --no-pager
```

If enabled:

```bash
sudo systemctl status lx-annotate-data-recovery.service
sudo journalctl -u lx-annotate-data-recovery.service -n 200 --no-pager
sudo systemctl status lx-annotate-data-cleanup.service lx-annotate-data-cleanup.timer
sudo journalctl -u lx-annotate-data-cleanup.service -n 200 --no-pager
sudo systemctl status lx-annotate-emergency-storage-relief.service lx-annotate-emergency-storage-relief.timer
sudo journalctl -u lx-annotate-emergency-storage-relief.service -n 200 --no-pager
sudo systemctl status lx-annotate-hub-backup.service lx-annotate-hub-backup.timer
sudo journalctl -u lx-annotate-hub-backup.service -n 200 --no-pager
```

## NixOS evaluation and rebuild checks

From the LuxNix repository root:

```bash
nix flake check
sudo nixos-rebuild dry-run --flake .#$(hostname)
sudo nixos-rebuild switch --flake .#$(hostname)
```

Inspect the evaluated option values for a rebuilt host:

```bash
nixos-option services.luxnix.lxAnnotateLocal.enable
nixos-option services.luxnix.lxAnnotateLocal.django.hostname
nixos-option services.luxnix.lxAnnotateLocal.django.port
nixos-option services.luxnix.lxAnnotateLocal.runtime.mode
nixos-option services.luxnix.lxAnnotateLocal.runtime.encryptedDataDir
nixos-option services.luxnix.lxAnnotateLocal.runtime.externalServices.redisUrl
nixos-option services.luxnix.lxAnnotateLocal.database
nixos-option services.luxnix.lxAnnotateLocal.runtime.ffmpegWorker.mode
nixos-option services.luxnix.lxAnnotateLocal.runtime.inferenceWorker.mode
nixos-option services.luxnix.lxAnnotateLocal.runtime.trainingWorker.mode
nixos-option services.luxnix.lxAnnotateLocal.runtime.llmInferenceWorker.mode
```

## Failure triage shortcuts

```bash
sudo systemctl --failed
sudo systemctl reset-failed 'lx-annotate*'
sudo journalctl -p err..alert --since '24 hours ago' --no-pager
sudo journalctl -u 'lx-annotate*' -p err..alert --since '24 hours ago' --no-pager
sudo systemctl show lx-annotate.service -p ActiveState -p SubState -p Result -p ExecMainStatus -p NRestarts -p RestartUSec -p OOMPolicy
sudo systemctl show lx-annotate.service -p MemoryCurrent -p MemoryPeak -p TasksCurrent -p CPUUsageNSec
sudo dmesg -T | grep -Ei 'oom|killed process|lx-annotate|postgres|redis|nginx'
```

Restart order for ordinary application recovery:

```bash
sudo systemctl restart lx-annotate-runtime-env.service
sudo systemctl restart lx-annotate-migrate.service
sudo systemctl restart lx-annotate-master-key-check.service
sudo systemctl restart lx-annotate.service
sudo systemctl restart lx-annotate-celery-worker.service lx-annotate-celery-pipeline-worker.service lx-annotate-celery-ffmpeg-worker.service
```

Full local stack restart:

```bash
sudo systemctl restart redis-lx-annotate.service postgresql.service
sudo systemctl restart lx-annotate.service nginx.service
sudo systemctl restart \
  lx-annotate-celery-worker.service \
  lx-annotate-celery-pipeline-worker.service \
  lx-annotate-celery-ffmpeg-worker.service
```

## Identify the failed service after a reboot

- For `vault-unreachable`, check the VPN route and configured listener. A TCP
  refusal occurs before AppRole authentication. Follow the
  [gs-02 storage, unseal and nginx checks](../../../../docs/vault-maintainer-operations.md#after-a-host-or-service-restart).
- For `lx-annotate-identity-salt-migration.service`, use the
  [aggregate report and review workflow](../../../../docs/center-identity-salt-activation.md#diagnose-the-latest-attempt).
  Check the application journal namespace even when the web service is healthy.
- For `lx-annotate-identity-salts.service`, check provisioning below.

## Center identity salt enrollment fails

On hosts with `django.centerIdentitySalt = true`,
`lx-annotate-identity-salts.service` must succeed before `lx-annotate-runtime-env`
starts. Inspect the chain and metadata only. The manifest contains paths, and
receipts are SHA-256 pins:

```bash
sudo systemctl status vault-auth-setup.service managed-secrets-setup.service lx-annotate-identity-salts.service
sudo journalctl -u managed-secrets-setup.service -u lx-annotate-identity-salts.service -b --no-pager
luxnix-vault-enrollment-status
sudo stat -c '%a %U:%G %F %n' /etc/secrets/vault/lx_annotate_identity_keyring.yml
sudo ls -l /var/lib/lx-annotate-identity-salts/
```

- `Vault runtime credentials are unavailable`: fix Vault enrollment first. The
  center source is never generated locally.
- `Center salt copies differ from the Vault source` or `does not match its
  enrollment receipt`: Vault material changed after enrollment. Stop and
  investigate on gs-02; do not delete copies.
- `Previously enrolled salt is missing`: restore the machine salt from backup.
- `Identity keyring does not match the expected center` (Django): the manifest
  has no `center_id`. Re-run `lx-annotate-identity-salts.service` on the current
  revision.

See [Center identity salt activation](../../../../docs/center-identity-salt-activation.md).

## Master-key gate rejects secret permissions

`Secret files must be private regular files owned by root or the service user`
means metadata was rejected before decryption. Older LuxNix configurations used
root-owned `0640` application keys; endoreg_db rejects all group/other access.
Inspect metadata without displaying the key:

```bash
sudo stat -c '%a %U:%G %F %n' /etc/secrets/vault/lx_annotate_master_key
```

Both generated and Vault-backed application keys now use the configured EndoReg
service user/group and `0600`. Apply the reviewed configuration through the normal
deployment workflow. Managed-secrets reconciles existing permissions; Vault refresh
still refuses different key bytes. Never delete or regenerate the key to repair
permissions. Custom key paths must also be private and readable by the service.
Verify the master-key gate before starting dependent services, following the
startup sequence above. Passing permissions alone does not verify decryption.

## Low media space

On gc-10 the additional `lx-annotate-media-cleanup.timer` starts with LX-Annotate
1.9.4. It checks the media filesystem after boot and 30 minutes after each run.
The site setting `runtime.mediaCleanupFreePercent` is 20 on gc-10 and zero
(disabled) elsewhere. At or above the threshold the command exits before
scanning. The threshold triggers a full pass and does not guarantee a reserve.

```bash
df -h / /var/lib/lx-annotate/data/storage
systemctl list-timers lx-annotate-media-cleanup.timer
sudo journalctl --namespace=lx-annotate -u lx-annotate-media-cleanup.service -n 30
```

In the configured application environment, run
`lx-annotate-manage reclaim_media_storage` for an unconditional dry run.
The service adds `--below-free-percent 20` and only requests `--apply` when
`runtime.automaticMediaCleanup` is enabled. Both modes share the periodic
worker lock. A lock timeout fails the pass and the timer retries next cycle.
The command checks all eligible upload jobs, including those beyond the
worker's first 25. Each staging reaper can remove up to 250 verified entries.
No grace period, ownership check or active lease is bypassed.

Compare `free_before` and `free_after` with the individual freed byte counts.
Concurrent writes and shared filesystem extents can change the observed gain.
Review `source_blockers` and staging `bytes_by_decision` when space stays low.
Do not sum staging inventory with upload source sizes as they can overlap.
Unknown scratch files and historical streaming directories need separate
reference, integrity and last-copy checks. Never purge the live HLS tree.
