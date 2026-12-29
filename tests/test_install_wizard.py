"""Apply drafts only to isolated copies of the inventory inputs."""

import json
from pathlib import Path
import shutil
import stat
import subprocess

import pytest

from lx_administration import cli, setup_guide, wizard
from lx_administration.models.ansible.merged_host_vars import MergedHostVars
from lx_administration.yaml import load_unique_yaml_file


HUB = wizard.INVENTORY / "host_vars/gs-02.yml"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    for path in (
        wizard.HOSTS,
        wizard.HOME_HOSTS,
        Path("flake.lock"),
        wizard.INVENTORY / "group_vars/base_server.yml",
        HUB,
        Path("autoconf/config.yml"),
        wizard.INVENTORY / "group_vars/all/30-nix.yml",
        wizard.INVENTORY / "group_vars/gpu_client.yml",
        wizard.INVENTORY / "group_vars/lx_annotate_site.yml",
    ):
        (root / path.parent).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, root / path)
    (root / "systems/x86_64-linux").mkdir(parents=True)
    monkeypatch.chdir(root)
    data = wizard.catalog()
    address = next(data["Prefix"] + str(i) for i in range(254, 0, -1) if data["Prefix"] + str(i) not in data["Taken"])
    return dict(
        Purpose="server", Host="wizard-test", Address=address, Center="", English=False, HubAdmin=False, Repo="/opt/lux"
    )


@pytest.mark.parametrize(
    "purpose,group",
    [("server", "base_server"), ("gpu-server", "gpu_server"), ("laptop", None), ("study-client", "gpu_client")],
)
def test_apply(machine, purpose, group):
    study = purpose == "study-client"
    machine.update(
        Purpose=purpose,
        English=True,
        Center="center_a" if study else "",
        HubAdmin=study,
        Server="gs-02" if study else "",
    )
    draft = wizard.plan(machine)
    assert draft == wizard.plan(machine)
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    host = machine["Host"]
    addresses, groups = wizard.parse_inventory(wizard.HOSTS)
    assert addresses[host] == machine["Address"]
    expected = {"all", "language_english", "active_clients", "operator_unlocked_secrets"}
    if group:
        expected.add(group)
    if study:
        expected.update({"lx_annotate_site", "endoreg_client", wizard.ADMIN})
    assert {g for g, v in groups.items() if host in v} == expected
    values = load_unique_yaml_file(wizard.INVENTORY / f"host_vars/{host}.yml")
    assert MergedHostVars(**values).get_host_platform() == "x86_64-linux"
    assert values["host_luxnix"]["generic_settings.systemStateVersion"] == wizard.initial_state_version()
    assert (host in load_unique_yaml_file(wizard.HOME_HOSTS)["hosts"]) == study
    assert (wizard.INVENTORY / f"host_vars/home/{host}.yml").exists() == study
    assert values["host_luxnix"]["storage.operatorUnlocked.layout"] == '"boot-luks"'
    if study:
        assert values["host_roles"]["endoreg-client.defaultCenterKey"] == '"center_a"'
        assert values["host_luxnix"]["vault.client.auth.deferUntilProvisioned"] == "false"
        nodes = load_unique_yaml_file(HUB)["host_services"][wizard.NODES]
        assert nodes.count(f'nodeKey = "{host}"') == 1
        assert 'centerKey = "center_a"' in nodes and f"/{host}-source-node-secret" in nodes
    else:
        assert str(HUB) not in draft
        assert ("desktop.enable" in values["host_roles"]) == (purpose == "laptop")
    with pytest.raises(ValueError):
        wizard.plan(machine)


@pytest.mark.parametrize(
    "changes",
    [
        {"Host": "gs-02"},
        {"Host": "../escape"},
        {"Address": "127.0.0.1"},
        {"Repo": "/tmp/source"},
        {"HubAdmin": True},
        {"Center": "unexpected"},
        {"Purpose": "study-client"},
        {"Purpose": "study-client", "Center": "${invalid}"},
        {"Purpose": "unknown"},
    ],
)
def test_reject(machine, changes):
    with pytest.raises(ValueError):
        wizard.plan(machine | changes)


def test_purpose_extension(machine, tmp_path, monkeypatch):
    purposes = tmp_path / "catalog.yml"
    monkeypatch.setattr(wizard, "PURPOSES", purposes)
    purposes.write_text("web:\n  label: Web server\n  groups: [base_server, nginx_host]\n")
    assert "[nginx_host]\n+wizard-test" in wizard.plan(machine | {"Purpose": "web"})
    for group in ("missing", "lx_annotate_site", wizard.ADMIN):
        purposes.write_text(f"web:\n  label: Web server\n  groups: [{group}]\n")
        with pytest.raises(ValueError):
            wizard.plan(machine | {"Purpose": "web"})


def test_changed_inventory_requires_new_review(machine):
    reviewed = wizard.catalog()
    with wizard.HOSTS.open("a") as hosts:
        hosts.write("\nnew-reservation\n")
    with pytest.raises(ValueError, match="changed during review"):
        wizard.plan(machine, reviewed)


def test_refuse_ambiguous_receiver(machine):
    HUB.write_text(HUB.read_text().replace("gs-02 central hub", "changed"))
    with pytest.raises(ValueError, match="receiver list"):
        wizard.plan(machine | {"Purpose": "study-client", "Server": "gs-02", "Center": "center_a"})


def test_output(machine, monkeypatch, tmp_path, capsys):
    def interview(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(machine))

    monkeypatch.setattr(subprocess, "run", interview)
    output = tmp_path / "draft.patch"
    argv = ["wizard", "--output", str(output)]
    cli.main(argv)
    streams = capsys.readouterr()
    assert f"wizard-test,wizard-test.intern,{machine['Address']}" in streams.err
    assert not streams.out and b"ssh_host_ed25519" not in output.read_bytes()
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    before = output.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(argv)
    assert before == output.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(["wizard", "--output", "draft.patch"])


def test_first_laptop_without_servers(machine, capsys):
    wizard.HOSTS.write_text("[all]\n")
    draft = wizard.plan(machine | {"Purpose": "laptop"})
    assert "vault.client" not in draft and "hub-pki" not in draft
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    assert wizard.catalog()["Servers"] == []
    cli.main(["wizard", "--guide", machine["Host"]])
    guide = capsys.readouterr().err
    assert "local setup can continue" in guide and "identity guard is inactive" in guide
    assert "sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub" in guide
    assert "never the installer key" in guide and "docs/ssh-host-identity.md" in guide
    assert not wizard.SSH_REGISTRY.exists()


def public_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode()


def test_ssh_guidance_requires_one_consistent_key(machine):
    from scripts.vault.site_enrollment_preflight import ssh_identity_is_pinned

    registry = wizard.SSH_REGISTRY
    registry.parent.mkdir(parents=True)

    host, address = machine["Host"], machine["Address"]
    entry = f"{host},{host}.intern,{address} {public_key()}\n"
    registry.write_text(entry)
    assert "entry found" in wizard.ssh_guidance(host, address)
    assert ssh_identity_is_pinned(registry, host, address)
    for data, message in [
        ("", "No Ed25519 host key registered"),
        (entry.replace(f",{address}", ""), "Incomplete"),
        (entry + f"{address} {public_key()}\n", "Conflicting"),
    ]:
        registry.write_text(data)
        advice = wizard.ssh_guidance(host, address)
        assert advice.startswith(message) and entry.split()[2] not in advice
        assert not ssh_identity_is_pinned(registry, host, address)
        assert registry.read_text() == data


def test_server_and_center_policy(machine, tmp_path, monkeypatch):
    routes = tmp_path / "network.yml"
    monkeypatch.setattr(wizard, "NETWORK", routes)
    policy = """servers:
  s-01: {url: 'https://service.test:8200', backend: openbao}
inference:
  gs-01:
    url: 'https://inference.test'
    provider: vllm
    model: model
    centers: [center_a]
    caFile: /run/secrets/ca
    clientCertificateFile: /run/secrets/cert
    clientKeyFile: /run/secrets/key
"""
    routes.write_text(policy)
    ordinary = wizard.plan(machine | {"Purpose": "laptop", "Server": "s-01"})
    assert "vault.backend" in ordinary and "vault.client.hubSite.enable: 'true'" in ordinary
    assert "vault.client.hubPki.enable: 'false'" in ordinary
    request = machine | {"Purpose": "study-client", "Server": "gs-02", "Offload": "gs-01", "Center": "center_a"}
    draft = wizard.plan(request)
    assert "runtime.llm.clientKeyFile" in draft and "vault.client.hubPki.enable" not in draft
    with pytest.raises(ValueError):
        wizard.plan(request | {"Center": "center_b"})
    with pytest.raises(ValueError):
        wizard.plan(request | {"Server": "s-01"})
    for wrong in ("http://inference.test", "https://key@inference.test", "https://inference.test/api"):
        routes.write_text(policy.replace("https://inference.test", wrong))
        with pytest.raises(ValueError, match="HTTPS"):
            wizard.catalog()
        assert "vault.client" not in wizard.plan(machine | {"Purpose": "laptop"}, local=True)


def test_server_can_defer_vpn(machine):
    assert "aglnet.client.enable: lib.mkForce false" in wizard.plan(machine | {"DeferVPN": True})
    assert "aglnet.client.enable" not in wizard.plan(machine)
    with pytest.raises(ValueError, match="VPN deferral"):
        wizard.plan(machine | {"Purpose": "study-client", "DeferVPN": True})


@pytest.mark.parametrize("approve", [True, False])
@pytest.mark.parametrize("manual", [True, False])
def test_guided_disk_review(machine, tmp_path, monkeypatch, approve, manual):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    context = setup_guide.Context(machine["Host"], Path.cwd(), tmp_path / "host.yml")
    report = tmp_path / "report.json"
    report.write_text(hardware().model_dump_json())
    disk = hardware().disks[0]
    source = ["manual", "UEFI", disk.path, disk.serial, str(disk.size)] if manual else [str(report), "1"]
    answers = iter([*source, "12345678-1234-1234-1234-123456789abc"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(wizard, "confirm", lambda prompt: approve)
    setup_guide.run_disks(context)
    assert setup_guide.check_disks(context).done is approve
    assert context.profile.exists() is approve
    if approve:
        assert stat.S_IMODE(context.profile.stat().st_mode) == 0o600
        assert setup_guide.read_profile(context, context.profile)["disks"][0]["path"] == hardware().disks[0].path
        with pytest.raises(ValueError, match="existing"):
            setup_guide.run_disks(context)


@pytest.mark.parametrize("record", [
    ["BIOS"],
    ["UEFI", "/dev/disk/by-id/usb-stick"],
    ["UEFI", "/dev/disk/by-id/ata-disk-part1", "disk", "4096"],
    ["UEFI", "/dev/disk/by-id/ata-disk", "disk", "4096", ""],
])
def test_manual_record_stops_before_a_patch(machine, tmp_path, monkeypatch, record):
    context = setup_guide.Context(machine["Host"], Path.cwd(), tmp_path / "host.yml")
    answers = iter(["manual", *record])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(wizard, "apply_reviewed", lambda *a: pytest.fail("unexpected patch"))
    with pytest.raises(ValueError):
        setup_guide.run_disks(context)
    assert not context.profile.exists()


def hardware():
    return wizard.hw.Hardware(
        cpu_threads=2,
        memory_mib=4096,
        nvidia=False,
        uefi=True,
        disks=[dict(path=f"/dev/disk/by-id/disk-{i}", serial=str(i), size=2**37) for i in range(5)],
    )


@pytest.mark.parametrize("level,count", [(0, 1), (1, 3), (10, 5)])
def test_disk_plan(machine, level, count):
    report = hardware()
    assert any("one build" in line for line in report.advice())
    draft = wizard.plan(machine | {"Level": level, "Selection": list(range(1, count + 1))}, hardware=report)
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    assert "by-id/disk-0" in Path("systems/x86_64-linux/wizard-test/disks.nix").read_text()
    settings = load_unique_yaml_file(wizard.INVENTORY / "host_vars/wizard-test.yml")["host_luxnix"]
    assert settings.get("storage.arrays.archive.level", 0) == level
    assert settings.get("storage.arrays.archive.members", "").count("by-id/") == count - 1


@pytest.mark.parametrize("level,indices", [(1, [1, 1, 2]), (0, [0]), (10, [1, 2, 3]), (5, [1]), (1, [1, 2, 6])])
def test_bad_storage(level, indices):
    with pytest.raises(ValueError):
        wizard.hw.layout(hardware(), indices, level)


def test_exclude_in_use_or_unidentified():
    disk = dict(
        path="/dev/sda",
        type="disk",
        size=2**37,
        serial="A",
        ro=False,
        rm=False,
        tran="ata",
        pttype=None,
        fstype=None,
        mountpoints=[None],
    )
    devices = [disk] + [
        disk | v
        for v in (
            {"children": [{}]},
            {"pttype": "gpt"},
            {"fstype": "crypto_LUKS"},
            {"rm": True},
            {"ro": True},
            {"serial": ""},
            {"mountpoints": ["/"]},
            {"tran": "usb"},
        )
    ]
    assert len(list(wizard.hw.candidates(devices, {disk["path"]: "/dev/disk/by-id/ata-A"}))) == 1


def test_registration_skips_edit_menu_but_keeps_reservations(machine, monkeypatch):
    def interview(cmd, **kwargs):
        catalog = json.loads(cmd[1])
        assert catalog["Existing"] == [] and "gs-02" in catalog["Taken"]
        return subprocess.CompletedProcess(cmd, 3, stdout="")

    monkeypatch.setattr(subprocess, "run", interview)
    with pytest.raises(SystemExit) as stopped:
        wizard.main(["--apply"], registering=True)
    assert stopped.value.code == 3


def test_apply_review(machine, monkeypatch):
    import io

    machine.update(Purpose="laptop")
    execute = subprocess.run

    def invoke(cmd, **kwargs):
        if cmd[0] == "git":
            return execute(cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(machine))

    monkeypatch.setattr(subprocess, "run", invoke)
    monkeypatch.setattr(wizard, "NETWORK", Path("absent"))
    for answer, applied in [("n", False), ("y", True)]:
        monkeypatch.setattr(wizard.sys, "stdin", io.StringIO(answer))
        cli.main(["wizard", "--local", "--apply"])
        assert (machine["Host"] in wizard.parse_inventory(wizard.HOSTS)[0]) == applied


def test_setup_delegation(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    cli.main(["wizard", "run", "generate"])
    assert calls == [["devenv", "tasks", "run", "autoconf:" + step] for step in ("check", "generate")]
    monkeypatch.setattr("builtins.input", lambda _: "n")
    cli.main(["wizard", "run", "bootstrap"])
    assert len(calls) == 2
    from lx_administration.storage import boot_setup

    monkeypatch.setattr(boot_setup, "main", calls.append)
    cli.main(["wizard", "run", "migrate", "--backup"])
    assert calls[-1] == ["guide", "--backup"]


def other_actions(monkeypatch):
    """Open the list of named steps, as the operator does with o."""
    from lx_administration.encryption_choices import STEPS
    from lx_administration.storage import encryption_guide as guide

    monkeypatch.setattr(
        guide, "choose", lambda spec, state, device: guide.Choice(steps=tuple(STEPS)[1:], device=device)
    )


@pytest.mark.parametrize(
    "choice, expected",
    [
        ("cancel", []),
        ("status", ["status"]),
        ("check", ["guide", "--preflight-only"]),
        ("start ram", ["guide", "--backup", "--launch-ram"]),
        ("start", ["guide", "--backup"]),
        ("start-no-backup", ["guide"]),
        ("start-no-backup ram", ["guide", "--launch-ram"]),
        ("resume", ["guide"]),
        ("resume ram", ["guide", "--launch-ram"]),
        ("verify", ["verify"]),
        ("verify ram", None),
        ("format-usb", ["format-usb"]),
        ("format-usb ram", None),
        ("resume --apply", None),
        ("", None),
    ],
)
def test_encryption_wizard(monkeypatch, choice, expected):
    from lx_administration.storage import boot_setup as setup

    other_actions(monkeypatch)
    calls = []
    monkeypatch.setattr(setup, "current_host", lambda config: "local")
    monkeypatch.setattr(setup, "target_spec", lambda config, host: (host, None))
    monkeypatch.setattr(setup, "show_target", lambda spec, stream: calls.append(spec))
    monkeypatch.setattr(setup, "main", calls.append)

    def interview(cmd, **kwargs):
        assert cmd[1] == "encrypt" and calls == ["local"]
        assert any(item.startswith("start-no-backup ") for item in cmd[2:])
        return subprocess.CompletedProcess(cmd, 0, stdout=choice + "\n")

    monkeypatch.setattr(subprocess, "run", interview)
    if expected is None:
        with pytest.raises(SystemExit):
            cli.main(["wizard", "encrypt"])
    else:
        cli.main(["wizard", "encrypt"])
    if expected:
        assert calls.pop() == [*expected, "--host", "local"]
    assert calls == ["local"]


@pytest.mark.parametrize("options", [[], ["--step", "continue"]])
def test_encryption_runs_the_accepted_action(monkeypatch, options):
    from lx_administration.storage import boot_setup as setup, encryption_guide as guide

    calls = []
    monkeypatch.setattr(setup, "target_spec", lambda config, host: ({"host": host}, None))
    monkeypatch.setattr(setup, "show_target", lambda spec, stream: None)
    monkeypatch.setattr(setup, "main", calls.append)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected menu"))
    command = ("migrate", "--launch-ram", "--host", "demo")
    monkeypatch.setattr(guide, "choose", lambda *a: guide.Choice(command))
    cli.main(["wizard", "encrypt", "--host", "demo", *options])
    assert calls == [["guide", "--launch-ram", "--host", "demo"]]
    calls.clear()
    for stop in (EOFError, KeyboardInterrupt):
        monkeypatch.setattr(guide, "choose", lambda *a, stop=stop: (_ for _ in ()).throw(stop))
        cli.main(["wizard", "encrypt", "--host", "demo", *options])
    assert calls == []


@pytest.mark.parametrize("step", ["check", "start", "start-no-backup", "resume"])
def test_wizard_recovery_device_reaches_guide(monkeypatch, step):
    from lx_administration.storage import boot_guide, boot_setup

    calls = []
    monkeypatch.setattr(boot_setup, "target_spec", lambda config, host: (host, None))
    other_actions(monkeypatch)
    monkeypatch.setattr(boot_setup, "show_target", lambda spec, stream: None)
    monkeypatch.setattr(boot_guide, "run", lambda host, config, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout=step))
    cli.main(["wizard", "encrypt", "--host", "demo", "--device", "/dev/sdb1"])
    assert len(calls) == 1 and calls[0]["device"] == "/dev/sdb1"
    assert (calls[0]["backup"] is not None) == (step == "start")
    assert calls[0]["preflight_only"] == (step == "check")


@pytest.mark.parametrize("step,device", [
    ("format-usb", "/dev/sdb"), ("format-usb", "/dev/disk/by-id/usb-Demo-0:0-part1"),
    ("format-usb", "/dev/disk/by-id/nvme-demo"),
    ("status", "/dev/sdb1"), ("verify", "/dev/sdb1"), ("start", "/recovery"),
    ("resume", "/dev/../etc"), ("start-no-backup", "/dev/sdb1 --apply"),
])
def test_wizard_rejects_invalid_device(monkeypatch, step, device):
    from lx_administration.storage import boot_setup

    monkeypatch.setattr(boot_setup, "target_spec", lambda config, host: (host, None))
    monkeypatch.setattr(boot_setup, "show_target", lambda spec, stream: None)
    monkeypatch.setattr(boot_setup, "main", lambda args: pytest.fail("unexpected storage call"))
    with pytest.raises(SystemExit) as error:
        cli.main(["wizard", "encrypt", "--host", "demo", "--step", step, "--device", device])
    assert error.value.code == 2


def test_encryption_rejects_unknown_target_before_interview(monkeypatch, capsys):
    from lx_administration.storage import boot_setup as setup

    def reject(config, host):
        assert host == "unknown"
        raise setup.migration.MigrationError("Unknown target")

    monkeypatch.setattr(setup, "target_spec", reject)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected interview"))
    with pytest.raises(SystemExit) as stop:
        cli.main(["wizard", "encrypt", "--host", "unknown"])
    assert stop.value.code == 1
    assert "Unknown target" in capsys.readouterr().err


def test_network_independent_of_inventory(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)

    def run(cmd, **kwargs):
        assert cmd[1:] == ["network"]
        return subprocess.CompletedProcess(cmd, 0, stdout="host_nixos: {}\n")

    monkeypatch.setattr(subprocess, "run", run)
    cli.main(["wizard", "network"])
    assert capsys.readouterr().out == "host_nixos: {}\n"
    with pytest.raises(SystemExit):
        cli.main(["wizard", "network", "--apply"])


def test_network_local_trust(machine, tmp_path, monkeypatch, capsys):
    import io

    monkeypatch.setenv("HOME", str(tmp_path))
    known = tmp_path / ".ssh/known_hosts"
    run = subprocess.run

    def network(cmd, **kwargs):
        if cmd[1:] == ["network"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="ssh-host\n")
        return run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", network)

    def visit(answers):
        monkeypatch.setattr(wizard.sys, "stdin", io.StringIO("s-02\n" + answers))
        cli.main(["wizard", "network"])

    key = public_key()
    visit(key + "\n:q\n")
    assert not known.parent.exists()
    with pytest.raises(SystemExit):
        visit("ssh-ed25519 " + "A" * 68 + "\ntrust s-02\n")
    assert not known.exists()
    visit(key + " ignored comment\ntrust s-02\n")
    assert "SHA256:" in capsys.readouterr().err
    entry = f"s-02,s-02.intern,172.16.255.12 {key}\n"
    assert known.read_text() == entry and stat.S_IMODE(known.stat().st_mode) == 0o600
    assert not wizard.SSH_REGISTRY.exists()

    wizard.SSH_REGISTRY.parent.mkdir(parents=True)
    wizard.SSH_REGISTRY.write_text(entry)
    visit("trust s-02\n")
    assert known.read_text() == entry
    known.write_text(f"# preserve\ns-02 {key}")
    visit("trust s-02\n")
    assert known.read_text() == f"# preserve\ns-02 {key}\ns-02.intern,172.16.255.12 {key}\n"
    known.write_text(f"172.16.255.12 {public_key()}\n")
    run(["ssh-keygen", "-H", "-f", known], check=True, capture_output=True)
    before = known.read_bytes()
    with pytest.raises(SystemExit):
        visit("trust s-02\n")
    assert "Conflicting SSH host key" in capsys.readouterr().err
    assert known.read_bytes() == before and wizard.SSH_REGISTRY.read_text() == entry


def test_shared_vpn_address_cannot_be_pinned(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("builtins.input", lambda prompt: "h-01")
    with pytest.raises(ValueError, match="shared by h-01, s-01"):
        wizard.trust_machine(dict.fromkeys(("s-01", "h-01"), "172.16.255.1"))
    assert not (tmp_path / ".ssh").exists()


def test_host_key_rejects_unsafe_destination(tmp_path):
    known = tmp_path / "known_hosts"
    other = tmp_path / "other"
    other.write_text("# preserve")
    known.symlink_to(other)
    with pytest.raises(OSError):
        wizard.append_host_key(known, ("server",), public_key().encode())
    other.chmod(0o666)
    with pytest.raises(ValueError, match="permissions"):
        wizard.append_host_key(other, ("server",), public_key().encode())
    assert other.read_text() == "# preserve"


def test_network_fleet(machine, monkeypatch, capsys):
    def run(cmd, **kwargs):
        if cmd[1] == "network":
            return subprocess.CompletedProcess(cmd, 0, stdout="fleet\n")
        assert "gs-02" in json.loads(cmd[1])["Existing"]
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(dict(Action="address", Host="gs-02", Address=machine["Address"]))
        )

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: False)
    cli.main(["wizard", "network"])
    streams = capsys.readouterr()
    assert "VPN reservations" in streams.err and "approved" in streams.err
    assert f"gs-02,gs-02.intern,{machine['Address']}" in streams.err
    assert f"+gs-02 ansible_host={machine['Address']}" in streams.out


def test_edit_and_generate(machine, monkeypatch, tmp_path):
    import io

    target = wizard.INVENTORY / "host_vars/gs-02.yml"
    target.write_text("host_roles: {}")
    change = tmp_path / "edit.py"
    change.write_text(
        "from pathlib import Path\nimport sys\np = Path(sys.argv[1])\n"
        "assert p.stat().st_mode & 0o077 == 0\np.write_text(p.read_text()+'\\nhost_services: {}\\n')\n"
    )
    monkeypatch.setenv("VISUAL", f"{wizard.sys.executable} {change}")
    stages = []
    monkeypatch.setattr(wizard, "run_stage", stages.append)
    for answer in ("n", "y"):
        monkeypatch.setattr(wizard.sys, "stdin", io.StringIO(answer + "\ny\n"))
        wizard.main(["--edit", "gs-02", "--apply"])
        assert ("host_services" in target.read_text()) == (answer == "y")
    assert stages == [["generate"]]
    with pytest.raises(SystemExit):
        wizard.main(["--edit", "gs-02", "--apply"])
    assert target.read_text().count("host_services") == 1


def test_address_edit(machine):
    addresses, groups = wizard.parse_inventory(wizard.HOSTS)
    edit = dict(Action="address", Host="gs-02", Address=machine["Address"])
    with pytest.raises(ValueError, match="reserved"):
        wizard.existing_edit(dict(edit, Address=addresses["gs-02"]))
    with pytest.raises(ValueError, match="existing"):
        wizard.existing_edit(dict(edit, Host="../gs-02"))
    _, _, draft = wizard.existing_edit(edit)
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    addresses["gs-02"] = machine["Address"]
    assert wizard.parse_inventory(wizard.HOSTS) == (addresses, groups)


def test_existing_machine_continues_setup(machine, monkeypatch):
    from lx_administration import setup_guide

    calls = []
    reply = json.dumps(dict(Action="continue", Host="gs-02"))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=reply))
    monkeypatch.setattr(setup_guide, "main", calls.append)
    wizard.main(["--apply"])
    assert calls == [["gs-02"]]


@pytest.mark.parametrize("action", ["network", "encrypt"])
def test_wizard_handoff(machine, monkeypatch, action):
    calls = []

    def run(cmd, **kwargs):
        if cmd[1] == "network":
            calls.append(cmd[1:])
            return subprocess.CompletedProcess(cmd, 0, stdout="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(dict(Action=action)))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(wizard, "encryption", lambda binary, args: calls.append(["encrypt", *args]))
    wizard.main(["--apply"])
    assert calls == [[action]]


def test_encryption_already_complete(monkeypatch, capsys):
    from lx_administration.storage import boot_setup as setup

    monkeypatch.setattr(setup.socket, "gethostname", lambda: "local")
    monkeypatch.setattr(setup, "live_root_is_luks2", lambda: True)
    monkeypatch.setattr(setup, "current_host", lambda config: setup.refuse_encrypted_root("local"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected conversion"))
    wizard.main(["encrypt"])
    message = capsys.readouterr().err
    assert "luxnix inspect local" in message and "STOPPED" not in message


@pytest.mark.parametrize("options, expected", [
    (["--step", "status"], ["status"]),
    (["--step", "format-usb", "--device", "/dev/disk/by-id/usb-Demo-0:0"],
     ["format-usb", "--device", "/dev/disk/by-id/usb-Demo-0:0"]),
    (["--step", "start", "--launch-ram"], ["guide", "--backup", "--launch-ram"]),
    (["--step", "start-no-backup"], ["guide"]),
    (["--step", "start-no-backup", "--launch-ram"], ["guide", "--launch-ram"]),
    (["--step", "start-no-backup", "--launch-ram", "--device", "/dev/sdb1"],
     ["guide", "--launch-ram", "--device", "/dev/sdb1"]),
    (["--step", "resume"], ["guide"]),
    (["--step", "check"], ["guide", "--preflight-only"]),
    (["--step", "verify"], ["verify"]),
])
def test_encryption_graphical_step(monkeypatch, options, expected):
    from lx_administration.storage import boot_setup as setup
    calls = []
    monkeypatch.setattr(setup, "target_spec", lambda config, host: (host, None))
    monkeypatch.setattr(setup, "show_target", lambda spec, stream: calls.append(spec))
    monkeypatch.setattr(setup, "main", calls.append)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("duplicate interview"))
    cli.main(["wizard", "encrypt", "--host", "demo", *options])
    assert calls == ["demo", [*expected, "--host", "demo"]]


@pytest.mark.parametrize("args", [["--launch-ram"], ["--step", "check", "--launch-ram"], ["--step", "apply"]])
def test_encryption_rejects_invalid_steps(args):
    with pytest.raises(SystemExit) as error:
        cli.main(["wizard", "encrypt", *args])
    assert error.value.code == 2


def app_answers(monkeypatch, *replies):
    answers = iter(replies)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))


@pytest.mark.parametrize("mode", ["", "2", "3"])
def test_container_review(machine, monkeypatch, mode):
    target = wizard.INVENTORY / "host_vars/gs-02.yml"
    original = target.read_text()
    image = "registry.test/records@sha256:" + "1" * 64
    app_answers(
        monkeypatch, "records", "invalid:latest", image, "/srv/records", "901", "902", mode,
        "8080", "65536", "8100", "records.test", "/run/tls/chain.pem", "/run/tls/key.pem",
    )
    _, before, draft = wizard.existing_edit({"Host": "gs-02", "Action": "app"})
    assert target.read_text() == before == original
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    services = load_unique_yaml_file(target)["host_services"]
    assert services[wizard.NODES] == wizard.load_unique_yaml(original)["host_services"][wizard.NODES]
    assert services["luxnix.protectedApps.records.image"] == json.dumps(image)
    assert ("luxnix.protectedApps.records.http.hostPort" in services) == bool(mode)
    key = 'luxnix.nginxProxies."records.test".port'
    assert (key in services) == (mode == "3")
    if mode == "3":
        assert services[key] == services["luxnix.protectedApps.records.http.hostPort"] == 8100
    app_answers(monkeypatch, "records")
    with pytest.raises(ValueError, match="already exists"):
        wizard.container_edit("gs-02", target.read_text())


def test_container_cancel_and_invalid_key(machine, monkeypatch):
    app_answers(monkeypatch, ":q")
    assert not wizard.existing_edit({"Host": "gs-02", "Action": "app"})[2]
    app_answers(
        monkeypatch, "records", "registry.test/records@sha256:" + "1" * 64, "/srv/records",
        "901", "902", "3", "8080", "8100", "records.test", "/run/chain.pem", "/nix/store/key.pem",
    )
    with pytest.raises(ValueError, match="outside the Nix store"):
        wizard.container_edit("gs-02", "host_services: {}\n")


def test_cancel_interview_writes_no_patch(machine, monkeypatch, tmp_path):
    output = tmp_path / "draft.patch"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 3, stdout=""))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["wizard", "--output", str(output)])
    assert stopped.value.code == 3 and not output.exists()


def test_blank_migration_device_discovers(monkeypatch):
    from lx_administration.encryption_choices import device_args
    from lx_administration.storage import boot_setup

    assert device_args("check", "") == []
    monkeypatch.setattr(boot_setup, "target_spec", lambda config, host: (host, None))
    monkeypatch.setattr(boot_setup, "show_target", lambda spec, stream: None)
    calls = []
    monkeypatch.setattr(boot_setup, "main", calls.append)
    cli.main(["wizard", "encrypt", "--host", "demo", "--step", "check", "--device", ""])
    assert calls == [["guide", "--preflight-only", "--host", "demo"]]
