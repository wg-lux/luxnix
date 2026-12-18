"""Detached, acknowledged activation with compatibility-bound automatic rollback.

No test activation, database restore, reboot or key changes. Run from a retained
root-owned copy so both worker and watchdog survive the controller disconnecting.

A switched generation may declare etc/luxnix/activation-acceptance.json. Its
acceptance units must pass a sustained observation window before the activation
can await acknowledgement; a failure returns to the bound previous generation at
once instead of waiting for the watchdog. Invariants compare state captured
before the switch with state after it and never restore data.

Without identical footprints or a receipt, --accept-data-rollback records the
operator policy that a rollback is acceptable and data is reconciled over SSH.

Every failed worker or recovery run, and every watchdog rollback, leaves a
secret-free report in the operator's desktop folder declared by
etc/luxnix/activation-failure-reports.json. Command output stays withheld.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import time

BASE = Path('/var/lib/luxnix-activation')
PUBLIC = Path('/run/luxnix-activation-status')
PROFILE = Path('/nix/var/nix/profiles/system')
CURRENT = Path('/run/current-system')
CLOSURE = re.compile(r'/nix/store/[a-z0-9]{32}-nixos-system-[^/]+')
ACCEPTANCE = 'etc/luxnix/activation-acceptance.json'
REPORTS = 'etc/luxnix/activation-failure-reports.json'
UNIT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.@-]{0,200}\.service')


def run(*args, timeout=120, env=None):
    result = subprocess.run(
        args, text=True, capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        raise ValueError(f'{Path(args[0]).name} failed ({result.returncode}); command output withheld to protect secrets; inspect the retained operation status and service journal')
    return result.stdout.strip()


def guarded(identifier):
    """Environment that lets the incoming connectivity guard admit this run."""
    return {**os.environ, 'LUXNIX_SAFE_ACTIVATION': identifier}


def private(path):
    info = path.lstat()
    if path.resolve() != path or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('Activation state must be root-private without symlinks')
    return info


def save(path, value):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        PUBLIC.mkdir(mode=0o755, exist_ok=True)
        info = PUBLIC.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('Unsafe public activation status directory')
        public = PUBLIC / (value['id'] + '.json')
        fd, name = tempfile.mkstemp(dir=PUBLIC)
        with os.fdopen(fd, 'w') as stream:
            json.dump({'id': value['id'], 'status': value['status']}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, 0o644)
        os.replace(name, public)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def locked(wait=False):
    if os.geteuid() != 0:
        raise ValueError('Activation requires root on the selected host')
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(BASE)
    fd = os.open(BASE / '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        private(BASE / '.lock')
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield
    finally:
        os.close(fd)


DATA_DIVERGENCE = 'operator-accepted-data-divergence'
RECONCILE = (
    'Rollback does not restore the database. Check wheel recovery and reconcile over '
    'SSH: inspect systemctl --failed and journalctl -u lx-annotate.service, then roll '
    'forward a fixed generation with devenv shell safe-switch <host>.')


def compatibility(previous, target, receipt=None, accept_data_rollback=False):
    name = 'etc/luxnix/activation-compatibility.json'
    left, right = Path(previous) / name, Path(target) / name
    if left.is_file() and right.is_file():
        a, b = json.loads(left.read_text()), json.loads(right.read_text())
        if a == b and set(a) == {'version', 'activation', 'units', 'etc', 'filesystems'} and a['version'] == 1:
            return 'identical-stateful-footprint'
    if receipt is None:
        if accept_data_rollback:
            # Operator policy: losing remote access costs more than reconciling
            # data after a rollback. Recorded and named in failure reports.
            return DATA_DIVERGENCE
        raise ValueError(
            'Stateful footprints differ or are absent; provide a reviewed '
            'exact-closure compatibility receipt, or pass --accept-data-rollback '
            'to accept reconciling data over SSH after a rollback')
    private(receipt)
    record = json.loads(receipt.read_text())
    if (set(record) != {'version', 'previous', 'target', 'assessor', 'safe_without_data_restore', 'evidence', 'sha256'}
            or record['version'] != 1 or record['previous'] != previous or record['target'] != target
            or not isinstance(record['assessor'], str) or not record['assessor'].strip()
            or record['safe_without_data_restore'] is not True):
        raise ValueError('Compatibility receipt must bind a reviewed application/database pair to these exact closures')
    evidence = Path(record['evidence'])
    private(evidence)
    if hashlib.sha256(evidence.read_bytes()).hexdigest() != record['sha256']:
        raise ValueError('Compatibility evidence changed')
    return 'named-compatibility-assessment'


def acceptance_contract(system):
    """Return the generation's validated acceptance contract, or None without one."""
    path = Path(system) / ACCEPTANCE
    if not path.is_file():
        return None
    contract = json.loads(path.read_text())

    def unit(value):
        return isinstance(value, str) and UNIT.fullmatch(value) is not None

    def bounded(key, low, high):
        return type(contract[key]) is int and low <= contract[key] <= high

    def invariant(item):
        return (
            isinstance(item, dict) and set(item) == {'name', 'before', 'after'}
            and isinstance(item['name'], str)
            and re.fullmatch('[a-z0-9-]{1,64}', item['name']) is not None
            and unit(item['before']) and unit(item['after'])
        )

    keys = {'version', 'units', 'invariants',
            'settle_seconds', 'attempts', 'interval_seconds'}
    valid = (
        isinstance(contract, dict) and set(contract) == keys
        and contract['version'] == 1
        and isinstance(contract['units'], list)
        and all(unit(item) for item in contract['units'])
        and isinstance(contract['invariants'], list)
        and all(invariant(item) for item in contract['invariants'])
        and len({item['name'] for item in contract['invariants']})
        == len(contract['invariants'])
        and bounded('settle_seconds', 0, 300) and bounded('attempts', 1, 10)
        and bounded('interval_seconds', 0, 120)
    )
    if not valid:
        raise ValueError(
            'Activation acceptance contract is malformed; rebuild the generation')
    return contract


def paired_invariants(previous, target):
    """Split target invariants by whether the running generation can baseline them.

    An invariant compares state across the switch, so it is only asserted when
    the outgoing generation provides the matching capture unit. The others are
    recorded as lacking a baseline instead of being reported as passed.
    """
    contract = acceptance_contract(target)
    if contract is None:
        return [], []
    outgoing = acceptance_contract(previous) or {'invariants': []}
    capture = {item['name']: item['before'] for item in outgoing['invariants']}
    paired = [(item['name'], capture[item['name']], item['after'])
              for item in contract['invariants'] if item['name'] in capture]
    unpaired = [item['name'] for item in contract['invariants']
                if item['name'] not in capture]
    return paired, unpaired


def observe(contract, paired):
    """Require every acceptance and invariant unit to pass on each observation."""
    time.sleep(contract['settle_seconds'])
    for attempt in range(contract['attempts']):
        if attempt:
            time.sleep(contract['interval_seconds'])
        for unit in [*contract['units'], *(after for _, _, after in paired)]:
            try:
                # restart re-runs oneshots that remain active after exit.
                run('systemctl', 'restart', unit, timeout=600)
            except (ValueError, subprocess.SubprocessError):
                raise ValueError(
                    f'Activation acceptance failed: {unit} did not pass '
                    f'observation {attempt + 1} of {contract["attempts"]}; '
                    f'inspect journalctl -u {unit}') from None


def report_folder(settings):
    """Open the report folder below the operator's home without following links."""
    parts = Path(str(settings.get('directory', ''))).parts
    if (set(settings) != {'version', 'user', 'directory'} or settings['version'] != 1
            or not isinstance(settings['user'], str) or not parts
            or parts[0] == '/' or '..' in parts):
        raise ValueError('Activation failure report settings are malformed')
    account = pwd.getpwnam(settings['user'])
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(account.pw_dir, flags)
    for part in parts:
        try:
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
                created = True
            except FileExistsError:
                created = False
            child = os.open(part, flags, dir_fd=fd)
        finally:
            os.close(fd)
        fd = child
        if created:
            os.fchown(fd, account.pw_uid, account.pw_gid)
    return fd, account


def report_failure(identifier, phase, error):
    """Leave a secret-free failure report on the operator's desktop.

    Reporting is evidence only: it never raises, so it cannot interrupt
    recovery. The reason for a missing report goes to the unit journal.
    """
    try:
        _, value = load(identifier)
        declared = [Path(value[key]) / REPORTS for key in ('target', 'previous')]
        source = next((path for path in declared if path.is_file()), None)
        if source is None:
            raise ValueError('neither generation declares a report folder')
        fd, account = report_folder(json.loads(source.read_text()))
        try:
            stamp = time.strftime('%Y%m%d-%H%M%S')
            name = f'activation-failed-{stamp}-{identifier}.log'
            lines = [
                'LuxNix activation failure report',
                f'time: {time.strftime("%Y-%m-%d %H:%M:%S %z")}',
                f'host: {os.uname().nodename}',
                f'activation: {identifier}',
                f'phase: {phase}',
                f'final status: {value["status"]}',
                f'action: {value["action"]}',
                f'previous generation: {value["previous"]}',
                f'target generation: {value["target"]}',
                f'acceptance: {value.get("acceptance", "not-recorded")}',
                f'compatibility: {value.get("compatibility", "not-recorded")}',
                f'wheel recovery: {value.get("wheel_recovery", "not-requested")}',
                f'rollback units: {value.get("rollback_units", "not-recorded")}',
                'invariants: '
                + json.dumps(value.get('invariants', {}), sort_keys=True),
                f'error: {error}',
                '',
                *([RECONCILE, '']
                  if value.get('compatibility') == DATA_DIVERGENCE else []),
                'Command output is withheld to protect secrets. Inspect as root:',
                f'  journalctl -u luxnix-activate-{identifier}.service',
                f'  journalctl -u luxnix-rollback-{identifier}.service',
                f'  {BASE / (identifier + ".json")}',
            ]
            out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                          0o600, dir_fd=fd)
            with os.fdopen(out, 'w') as stream:
                stream.write('\n'.join(lines) + '\n')
                os.fchown(stream.fileno(), account.pw_uid, account.pw_gid)
        finally:
            os.close(fd)
    except (ValueError, OSError, KeyError) as problem:
        print(f'Activation failure report was not written: {problem}', file=sys.stderr)


def load(identifier):
    if not re.fullmatch('[a-f0-9]{24}', identifier):
        raise ValueError('Invalid activation identifier')
    path = BASE / (identifier + '.json')
    private(path)
    value = json.loads(path.read_text())
    if value['id'] != identifier:
        raise ValueError('Wrong activation record')
    return path, value


def retained_helper():
    script = Path(__file__).resolve()
    if script.stat().st_uid != 0 or script.stat().st_mode & 0o022 or str(script).startswith('/tmp/'):
        raise ValueError('Use the retained root-owned activation helper')
    return script


def storage_preflight(target, action, *, required=False):
    """Check the candidate's storage before publishing a profile or rolling back."""
    candidate = Path(target)
    manifest = candidate / 'etc/luxnix/root-storage.json'
    helper = candidate / 'sw/bin/luxnix-root-preflight'
    if not manifest.is_file():
        if required:
            raise ValueError(
                'Generation has no storage admission contract; '
                'use independent recovery media'
            )
        return False
    if not helper.is_file():
        raise ValueError('Candidate storage admission helper is missing')
    run(str(helper), 'verify', '--system', target, '--action', action)
    return True


def wheel_state(value, action):
    hook = Path(value['target']) / 'etc/luxnix/wheel-recovery'
    run(str(hook), action, value['id'], timeout=600)


def start(target, action, receipt=None, accept_data_rollback=False, annotate=False):
    if not CLOSURE.fullmatch(target) or action not in {'boot', 'switch'}:
        raise ValueError('Select a built system closure and boot or switch')
    # Detached system services do not inherit the wrapper's pinned runtime tools.
    runtime_path = '--setenv=PATH=' + os.environ['PATH']
    script = retained_helper()
    previous = str(CURRENT.resolve(strict=True))
    identifier = hashlib.sha256((previous + target + action).encode()).hexdigest()[:24]
    if annotate:
        if action != 'switch' or not (Path(target) / 'etc/luxnix/wheel-recovery').is_file():
            raise ValueError('LX release requires a wheel recovery hook and live switch')
        identifier = hashlib.sha256((identifier + ':annotate').encode()).hexdigest()[:24]
    with locked():
        path = BASE / (identifier + '.json')
        for other in BASE.glob('*.json'):
            prior = json.loads(other.read_text())
            if prior.get('status') == 'accepted' and prior.get('target') == target and prior.get('action') == action and str(PROFILE.resolve()) == target and previous == target:
                return prior['id']
        if path.exists():
            _, existing = load(identifier)
            if existing['status'] in {'pending', 'running', 'awaiting-ack', 'accepted'}:
                return identifier
            if existing['status'] != 'preparing':
                raise ValueError('This activation was rolled back or interrupted; inspect its retained record before creating another release')
        for other in BASE.glob('*.json'):
            if json.loads(other.read_text()).get('status') in {'pending', 'running', 'awaiting-ack'}:
                raise ValueError('Another activation is pending acknowledgement')
        storage_guarded = any(
            (Path(system) / 'etc/luxnix/root-storage.json').is_file()
            for system in (previous, target)
        )
        storage_preflight(target, action, required=storage_guarded)
        storage_preflight(previous, action, required=storage_guarded)
        mode = compatibility(previous, target, receipt, accept_data_rollback)
        acceptance_contract(target)
        acceptance_contract(previous)
        record = {'id': identifier, 'previous': previous, 'target': target, 'action': action,
                  'status': 'preparing', 'annotate': annotate, 'compatibility': mode, 'created': time.time()}
        save(path, record)
        for label, closure in [('previous', previous), ('target', target)]:
            run('nix-store', '--add-root', str(BASE / (identifier + '-' + label)), '--indirect', '--realise', closure)
        # Arm recovery before launching the worker; its process is independent of SSH.
        timer = 'luxnix-rollback-' + identifier
        active = subprocess.run(['systemctl', 'is-active', '--quiet', timer + '.timer'], capture_output=True).returncode == 0
        if not active:
            run('systemd-run', '--unit=' + timer, '--on-active=35m',
                '--timer-property=AccuracySec=1s', '--property=Type=oneshot', '--property=TimeoutStartSec=35m',
                runtime_path,
                sys.executable, str(script), 'recover', '--id', identifier)
        record['status'] = 'pending'
        save(path, record)
        run('systemd-run', '--unit=luxnix-activate-' + identifier, '--property=Type=exec',
            '--property=KillMode=control-group', '--property=RuntimeMaxSec=32m',
            runtime_path,
            sys.executable, str(script), 'worker', '--id', identifier)
    return identifier


def worker(identifier):
    with locked(wait=True):
        path, value = load(identifier)
        if value['status'] != 'pending':
            return
        contract, paired = None, []
        try:
            storage_preflight(value['target'], value['action'], required=any(
                (Path(system) / 'etc/luxnix/root-storage.json').is_file()
                for system in (value['previous'], value['target'])
            ))
            admission = Path(value['target']) / 'etc/luxnix/wheel-preflight'
            try:
                admission.lstat()
            except FileNotFoundError:
                pass  # Generations without an immutable LX release have no hook.
            else:
                run(str(admission))
            # A boot activation leaves the outgoing generation running: there is
            # nothing to observe until the operator reboots.
            if value['action'] == 'switch':
                contract = acceptance_contract(value['target'])
                paired, unpaired = paired_invariants(
                    value['previous'], value['target'])
                # Capture baselines from the still-running outgoing generation.
                for _, before, _ in paired:
                    run('systemctl', 'restart', before, timeout=600)
                if contract is not None:
                    value['invariants'] = {
                        **{name: 'baselined' for name, _, _ in paired},
                        **{name: 'no-baseline' for name in unpaired},
                    }
                if value.get('annotate'):
                    run('systemctl', 'is-active', '--quiet', 'lx-annotate.service')
                    wheel_state(value, 'save')
                    value['wheel_saved'] = True
                    if contract is None:
                        contract = {'units': [], 'settle_seconds': 30, 'attempts': 3, 'interval_seconds': 20}
                    unit = 'lx-annotate-acceptance.service'
                    if unit not in contract['units']:
                        contract['units'].append(unit)
        except (ValueError, OSError, subprocess.SubprocessError):
            value['status'] = 'rejected'
            save(path, value)
            raise
        if contract is not None:
            value['acceptance'] = 'pending'
        elif (value['action'] == 'boot'
              and (Path(value['target']) / ACCEPTANCE).is_file()):
            value['acceptance'] = 'not-observed-until-boot'
        else:
            value['acceptance'] = 'not-declared'
        value['status'] = 'running'
        save(path, value)
    try:
        run('nix-env', '--profile', str(PROFILE), '--set', value['target'])
        run(value['target'] + '/bin/switch-to-configuration', value['action'],
            timeout=1800, env=guarded(identifier))
        if str(PROFILE.resolve()) != value['target'] or (value['action'] == 'switch' and str(CURRENT.resolve()) != value['target']):
            raise ValueError('Activation closure mismatch')
        if contract is not None:
            try:
                observe(contract, paired)
            except ValueError:
                with locked(wait=True):
                    path, value = load(identifier)
                    value['acceptance'] = 'failed'
                    save(path, value)
                raise
        with locked(wait=True):
            path, value = load(identifier)
            if contract is not None:
                value['acceptance'] = 'passed'
            value['status'] = 'awaiting-ack'
            save(path, value)
    except BaseException:
        recover(identifier, stop_worker=False)
        raise


def acknowledge(identifier):
    with locked(wait=True):
        path, value = load(identifier)
        if value['status'] == 'accepted':
            return
        if value['status'] != 'awaiting-ack' or str(PROFILE.resolve()) != value['target'] or (value['action'] == 'switch' and str(CURRENT.resolve()) != value['target']):
            raise ValueError('The reviewed activation has not completed')
        value['status'] = 'accepted'
        save(path, value)
    run('systemctl', 'stop', 'luxnix-rollback-' + identifier + '.timer')
    if value.get('wheel_saved'):
        wheel_state(value, 'discard')


def stop_activation_worker(identifier):
    unit = 'luxnix-activate-' + identifier + '.service'
    try:
        run('systemctl', 'stop', unit)
        return
    except (ValueError, subprocess.TimeoutExpired):
        # A transient unit may have been collected after RuntimeMaxSec expired.
        # Do not interpret arbitrary stop/bus failures as proof it is gone.
        expected = {'LoadState': 'not-found', 'ActiveState': 'inactive',
                    'MainPID': '0', 'ControlPID': '0'}
        result = subprocess.run(
            ['systemctl', 'show', unit, '--all',
             *('--property=' + name for name in expected)],
            text=True, capture_output=True, timeout=30)
        lines = result.stdout.splitlines()
        fields = dict(line.split('=', 1) for line in lines if '=' in line)
        if result.returncode in {0, 1, 4} and len(lines) == len(expected) and fields == expected:
            return
        raise ValueError('Activation worker could not be stopped or confirmed absent; rollback refused') from None


def recover(identifier, stop_worker=True):
    with locked(wait=True):
        path, value = load(identifier)
        if value['status'] in {'accepted', 'rolled-back', 'rejected'}:
            return
        # Serialize state inspection, worker termination and rollback against
        # start/ack/worker publication. Terminal records need no transient unit.
        if stop_worker:
            stop_activation_worker(identifier)
        value['status'] = 'recovering'
        save(path, value)
        storage_preflight(value['previous'], value['action'], required=(
            Path(value['target']) / 'etc/luxnix/root-storage.json').is_file())
        if value.get('wheel_saved'):
            try:
                run('systemctl', 'stop', 'lx-annotate-wheel-runtime.service', timeout=300)
                wheel_state(value, 'restore')
                value['wheel_recovery'] = 'restored'
            except (ValueError, OSError, subprocess.SubprocessError):
                # Always recover the previous network and SSH configuration.
                value['wheel_recovery'] = 'failed; reconcile over SSH'
        run('nix-env', '--profile', str(PROFILE), '--set', value['previous'])
        try:
            run(value['previous'] + '/bin/switch-to-configuration', value['action'],
                timeout=1800, env=guarded(identifier))
            if value.get('wheel_saved'):
                run('systemctl', 'restart', 'lx-annotate-acceptance.service', timeout=600)
            value['rollback_units'] = 'started'
        except (ValueError, OSError, subprocess.SubprocessError):
            # Units that fail to start (for example an application refusing a
            # database migrated by the target) do not undo the rollback: the
            # previous network and SSH configuration is active again.
            value['rollback_units'] = 'failed; reconcile over SSH'
        restored = str(PROFILE.resolve()) == value['previous'] and (
            value['action'] != 'switch' or str(CURRENT.resolve()) == value['previous'])
        if not restored:
            save(path, value)
            raise ValueError('Rollback did not restore the approved closure; inspect its retained record')
        value['status'] = 'rolled-back'
        save(path, value)
    if stop_worker:
        report_failure(identifier, 'watchdog', (
            'Activation was not acknowledged or its worker stopped; '
            'returned to the previous generation'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['start', 'worker', 'ack', 'recover', 'status'])
    parser.add_argument('--system')
    parser.add_argument('--action', choices=['boot', 'switch'])
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--annotate', action='store_true')
    parser.add_argument(
        '--accept-data-rollback', action='store_true',
        help='arm automatic rollback although the stateful footprint differs')
    parser.add_argument('--id')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == 'start':
            print(start(args.system or '', args.action or '', args.receipt,
                        args.accept_data_rollback, args.annotate))
        elif args.command == 'worker':
            worker(args.id)
        elif args.command == 'ack':
            acknowledge(args.id)
        elif args.command == 'recover':
            recover(args.id)
        else:
            if not re.fullmatch('[a-f0-9]{24}', args.id or ''):
                raise ValueError('Invalid activation identifier')
            print((PUBLIC / (args.id + '.json')).read_text())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        if args.command in {'worker', 'recover'}:
            report_failure(args.id or '', args.command, error)
        parser.exit(1, f'Activation recovery: {error}\n')

if __name__ == '__main__':
    main()
