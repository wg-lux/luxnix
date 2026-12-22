"""Run the actual sourced refresh helper with an expired bootstrap token."""

import os
import json
from pathlib import Path
import re
import shutil
import subprocess
import shlex
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "scripts/vault/refresh-client-auth.sh"


def test_client_authentication_waits_for_vpn_readiness():
    expression = f'''let
      f = builtins.getFlake "git+file://{ROOT}";
      inspect = configuration: let
        c = configuration.config;
        auth = c.systemd.services.vault-auth-setup;
        vpn = "openvpn-${{c.roles.aglnet.client.networkName}}.service";
      in {{
        inherit vpn;
        inherit (auth) after wants;
        vpnRequires = c.systemd.services."openvpn-${{c.roles.aglnet.client.networkName}}".requires or [];
      }};
      configured = f.nixosConfigurations.gc-10;
      withoutVpn = configured.extendModules {{ modules = [ {{
        roles.aglnet.client.enable = f.inputs.nixpkgs.lib.mkForce false;
      }} ]; }};
    in {{ configured = inspect configured; withoutVpn = inspect withoutVpn; }}'''
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=ROOT, capture_output=True, text=True, check=True, timeout=180,
    )
    cases = json.loads(result.stdout)
    configured = cases["configured"]
    assert configured["vpn"] in configured["after"]
    assert configured["vpn"] in configured["wants"]
    assert "managed-secrets-setup.service" not in configured["vpnRequires"]
    without_vpn = cases["withoutVpn"]
    assert without_vpn["vpn"] not in without_vpn["after"]
    assert without_vpn["vpn"] not in without_vpn["wants"]


def run_condition(tmp_path, auth):
    source = (ROOT / "modules/nixos/luxnix/vault/tools/auth.nix").read_text()
    condition = source.split("  vaultAuthProvisioningConditionScript =", 1)[1]
    script = condition.split("    write_status()", 1)[1].split("    missing=0", 1)[0]
    script = "write_status()" + script
    script += "auth_error=" + condition.split("    auth_error=", 1)[1].split(
        "  '';", 1
    )[0]
    for name, filename in (("runtimeEnvironmentFile", "vault.env"),
                           ("runtimeTokenFile", "vault.token"),
                           ("runtimeStatusFile", "enrollment-status"),
                           ("runtimeDir", ".")):
        script = script.replace("${lib.escapeShellArg " + name + "}",
                                shlex.quote(str(tmp_path / filename)))
    script = script.replace("${pkgs.coreutils}/bin/", "")
    script = script.replace("${pkgs.systemd}/bin/systemctl", "systemctl")
    script = script.replace("${vaultAuthSetupScript}", "authenticate")
    script = script.replace(
        "${vaultAuthErrorClassifierTool}/bin/luxnix-vault-classify-auth-error",
        "bash " + shlex.quote(str(ROOT / "scripts/vault/classify-auth-error.sh")),
    )
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c",
         "systemctl() { echo \"$*\" >> systemctl.log; };\n"
         "authenticate() { " + auth + "; };\n" + script],
        cwd=tmp_path, capture_output=True, text=True,
    )


FRESH = "printf fresh > vault.env; printf fresh > vault.token"


# Exit 255 is a temporary failure that systemd retries; exit 1 waits for an operator.
@pytest.mark.parametrize("outcome, auth, code", [
    ("ready", FRESH, 0),
    ("vault-unreachable", "echo 'dial tcp: connection refused' >&2; return 1", 255),
    ("vault-sealed", "echo 'Vault is sealed' >&2; return 1", 255),
    ("auth-rejected",
     "echo 'invalid role or secret ID test-only-sensitive' >&2; return 1", 1),
    # Success without credentials is never readiness (formerly offline-cached).
    ("vault-error", "return 0", 1),
    ("vault-error", "printf fresh > vault.env; : > vault.token", 1),
    ("vault-error", "printf fresh > vault.token; : > vault.env", 1),
])
def test_enrollment_status_requires_fresh_authentication(tmp_path, outcome, auth, code):
    (tmp_path / "vault.env").write_text("test-only-stale-env")
    (tmp_path / "vault.token").write_text("test-only-stale-token")
    result = run_condition(tmp_path, auth)
    assert result.returncode == code, result.stderr
    assert (tmp_path / "enrollment-status").read_text().strip() == outcome
    assert (tmp_path / "vault.env").exists() == (outcome == "ready")
    assert (tmp_path / "vault.token").exists() == (outcome == "ready")
    assert not list(tmp_path.glob(".vault-auth-error.*"))
    assert "test-only-sensitive" not in result.stderr
    assert (tmp_path / ".recovery-pending").exists() == (code == 255)
    assert not (tmp_path / "systemctl.log").exists()
    # The unit is declared in config.nix since the vault module split.
    config = (ROOT / "modules/nixos/luxnix/vault/config.nix").read_text()
    unit = config.split("services.vault-auth-setup =", 1)[1]
    assert re.search(r"else\s+vaultAuthProvisioningConditionScript;", unit)


def test_recovery_after_outage_restarts_refused_services(tmp_path):
    refused = "echo 'dial tcp: connection refused' >&2; return 1"
    outage = run_condition(tmp_path, refused)
    assert outage.returncode == 255
    recovered = run_condition(tmp_path, FRESH)
    assert recovered.returncode == 0, recovered.stderr
    assert not (tmp_path / ".recovery-pending").exists()
    assert (tmp_path / "systemctl.log").read_text().split("\n")[0] == (
        "--no-block --job-mode=fail start default.target"
    )
    # A later success without an outage queues nothing again.
    run_condition(tmp_path, FRESH)
    assert len((tmp_path / "systemctl.log").read_text().splitlines()) == 1


def test_auth_never_reports_offline_success():
    source = (ROOT / "modules/nixos/luxnix/vault/tools/auth.nix").read_text()
    setup = source.split("vaultAuthSetupScript =", 1)[1].split(
        "vaultAuthProvisioningConditionScript =", 1)[0]
    assert "allowOffline" not in setup
    assert "write_status offline-cached" not in source


def eval_host(host, attribute, wrap=""):
    expression = f'''
      let f = builtins.getFlake "git+file://{ROOT}";
      in {wrap} (f.nixosConfigurations.{host}.config.{attribute})
    '''
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("host, offline", [("gc-02", True), ("gc-10", True)])
def test_vault_outage_is_retried_and_named_not_a_dead_end(host, offline):
    unit = "systemd.services.vault-auth-setup"
    config = eval_host(host, f"{unit}.serviceConfig")
    assert config["Restart"] == "on-failure"
    assert config["RestartPreventExitStatus"] == "1"
    assert eval_host(host, f"{unit}.startLimitIntervalSec") == 0
    secrets = {
        name: eval_host(host, f"systemd.services.managed-secrets-setup.{name}")
        for name in ("after", "wants", "requires")
    }
    # readFile builds the script, so the assertion reads the deployed text.
    script = eval_host(
        host,
        "systemd.services.managed-secrets-setup.serviceConfig.ExecStart",
        wrap="builtins.readFile",
    )
    assert "vault-auth-setup.service" in secrets["after"]
    # allowOffline hosts reuse existing secrets and name the blocker meanwhile.
    assert ("vault-auth-setup.service" in secrets["wants"]) == offline
    assert ("vault-auth-setup.service" in secrets["requires"]) != offline
    assert ("BLOCKER: Vault authentication is unavailable" in script) == offline


def test_gc10_vault_cache_helper_is_in_the_generator_closure():
    references = eval_host(
        "gc-10",
        "roles.managed-secrets.customSecrets.lx_annotate_center_identity_source.generator",
        wrap="builtins.getContext",
    )
    assert any(path.endswith("-fetch_hub_secret.py") for path in references)


def test_certificate_service_can_resolve_authentication_tools():
    expression = f'''
      let f = builtins.getFlake "git+file://{ROOT}";
      in f.nixosConfigurations.gc-02.config.systemd.services
        .luxnix-vault-issue-hub-client-certificate.environment.PATH
    '''
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    path = json.loads(result.stdout)
    for command in ("vault", "jq", "getent"):
        executable = shutil.which(command, path=path)
        assert executable, f"{command} is missing from the service PATH"
        subprocess.run(
            [executable, "version" if command == "vault" else "--version"],
            env={"PATH": path}, capture_output=True, text=True, check=True,
        )
    # Without HOME, Vault resolves its token-helper config through getent before
    # contacting the server. Exercise that path with no live credentials.
    result = subprocess.run(
        [shutil.which("vault", path=path), "write", "auth/approle/login", "-"],
        input="{}", env={"PATH": path, "VAULT_ADDR": "http://127.0.0.1:1"},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert "connection refused" in result.stderr


@pytest.mark.parametrize("error, state", [
    (None, None),
    ("test-only-sensitive-error", "vault-error"),
    ("x509: certificate signed by unknown authority", "tls-trust-failed"),
    ("Vault is sealed", "vault-sealed"),
    ("dial tcp: connection refused", "vault-unreachable"),
    ("invalid role or secret ID", "auth-rejected"),
])
def test_refresh_ignores_expired_token_and_redacts_errors(tmp_path, error, state):
    fail = error is not None
    if not shutil.which("jq"):
        pytest.skip("jq is required by deployed refresh helper")
    vault = tmp_path / "vault"
    vault.write_text("""#!/usr/bin/env python3
import json, os, sys
assert not os.environ.get('VAULT_TOKEN'), 'expired token leaked into fresh login'
assert sys.argv[1:] == ['write', '-field=token', 'auth/approle/login', '-']
assert json.load(sys.stdin) == {
    'role_id':'test-only-role', 'secret_id':'test-only-secret'}
if os.environ.get('TEST_FAIL') == '1':
    print(os.environ['TEST_ERROR'] + ' test-only-sensitive-error', file=sys.stderr)
    sys.exit(2)
print('test-only-fresh-token')
""")
    vault.chmod(0o700)
    (tmp_path / "role").write_text("test-only-role\n")
    (tmp_path / "secret").write_text("test-only-secret\n")
    classifier = tmp_path / "classify-auth-error"
    classifier.write_text((ROOT / "scripts/vault/classify-auth-error.sh").read_text())
    classifier.chmod(0o700)
    env = dict(
        os.environ,
        PATH=str(tmp_path) + ":" + os.environ["PATH"],
        VAULT_TOKEN="test-only-expired",
        ROLE_ID_FILE=str(tmp_path / "role"),
        SECRET_ID_FILE=str(tmp_path / "secret"),
        TEST_FAIL=str(int(fail)),
        TEST_ERROR=error or "",
        TMPDIR=str(tmp_path),
        VAULT_AUTH_ERROR_CLASSIFIER=str(classifier),
    )
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            'source "$1"; if ! refresh_client_auth; then '
            'printenv VAULT_AUTH_STATE; exit 1; fi; '
            'test "$VAULT_TOKEN" = test-only-fresh-token',
            "_",
            str(HELPER),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == int(fail)
    assert not list(tmp_path.glob("tmp.*"))
    if fail:
        assert f"state: {state}" in result.stderr
        assert result.stdout.splitlines() == [state]
    assert "test-only-sensitive" not in result.stderr
    assert "test-only-fresh-token" not in result.stdout
    assert "test-only-secret" not in result.stderr


ISSUE_SCRIPT = (
    (ROOT / "modules/nixos/luxnix/vault/tools/client.nix")
    .read_text()
    .split("  issueHubClientCertificateScript =", 1)[1]
    .split("  '';", 1)[0]
)


def test_issuance_refreshes_after_cache_check_and_before_vault_write():
    assert ISSUE_SCRIPT.index("if cached_identity") < ISSUE_SCRIPT.index("refresh_client_auth")
    assert ISSUE_SCRIPT.index("refresh_client_auth") < ISSUE_SCRIPT.index("vault write -format=json")
    assert ISSUE_SCRIPT.index('if ! valid_identity "$cert_tmp"') < ISSUE_SCRIPT.index(
        'mv -f "$cert_tmp"'
    )
    assert ISSUE_SCRIPT.index('mv -f "$ca_tmp"') < ISSUE_SCRIPT.rindex("clientReissueMarker")


def client_identity(directory, case):
    """Issue a disposable EC client identity, optionally with one broken link."""
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=directory, check=True, capture_output=True)

    key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-noenc"]
    openssl("req", "-x509", *key, "-subj", "/CN=issuer", "-addext",
            "basicConstraints=critical,CA:TRUE", "-keyout", "ca.key", "-out", "ca")
    site = "gc-09.intern"
    cn = "gc-08.intern" if case == "wrong-cn" else site
    sans = {"wrong-san": "gc-08.intern", "wildcard": "*.intern",
            "extra-san": f"{site},DNS:gc-08.intern"}.get(case, site)
    purpose = "serverAuth" if case == "server" else "clientAuth"
    extensions = f"extendedKeyUsage={purpose}\n"
    if case != "no-san":
        extensions += f"subjectAltName=DNS:{sans}\n"
    (directory / "extensions").write_text(extensions)
    openssl("req", "-new", *key, "-subj", f"/CN={cn}", "-keyout", "key", "-out", "csr")
    dates = (["-not_before", "200101000000Z", "-not_after", "200102000000Z"]
             if case == "expired" else ["-days", "2"])
    openssl("x509", "-req", "-in", "csr", "-CA", "ca", "-CAkey", "ca.key", "-set_serial",
            "1", *dates, "-extfile", "extensions", "-out", "cert")
    if case == "wrong-key":
        shutil.copyfile(directory / "ca.key", directory / "key")
    if case == "wrong-ca":
        (directory / "ca").rename(directory / "issuer")
        openssl("req", "-x509", *key, "-subj", "/CN=issuer", "-keyout", "other", "-out", "ca")
    if case == "no-ca":
        (directory / "ca").unlink()


@pytest.mark.parametrize("case", [
    "valid", "wrong-cn", "wrong-san", "wildcard", "extra-san", "no-san", "expired",
    "wrong-key", "server", "no-ca", "wrong-ca",
])
def test_certificate_cache_and_outage_require_one_valid_site_identity(tmp_path, case):
    client_identity(tmp_path, case)
    # Use the deployed refresh helper and classifier against a disposable Vault CLI.
    # The fixture directory contains all test inputs and published files.
    classifier = tmp_path / "classify"
    shutil.copyfile(ROOT / "scripts/vault/classify-auth-error.sh", classifier)
    classifier.chmod(0o700)
    script = ISSUE_SCRIPT[ISSUE_SCRIPT.index("    valid_identity()"):]
    script = script.split("    VAULT_AUTH_ERROR_CLASSIFIER=", 1)[0] + """
    vault() {
      if [ "$2" = -field=token ]; then
        cat >/dev/null
        if [ "$failure" = rejected ]; then
          echo "invalid role or secret ID test-only-sensitive" >&2
          return 2
        fi
        echo test-only-fresh-token
        return
      fi
      touch renewal
      if [ "$failure" = issue ]; then
        jq -n --rawfile cert cert --rawfile key key --rawfile ca ca \
          '{data:{certificate:$cert,private_key:$key,issuing_ca:$ca}}'
      else
        echo "$failure test-only-sensitive" >&2
        return 2
      fi
    }
    # Without AppRole, the service must check its runtime token before issuance.
    if [ "$failure" != no-token ]; then
      source "$helper"
    """ + ISSUE_SCRIPT[ISSUE_SCRIPT.index("      if ! refresh_client_auth; then"):]
    script = script.replace("    ''}", "    fi").replace("''${", "${")
    (tmp_path / "role").write_text("test-only-role")
    (tmp_path / "secret").write_text("test-only-secret")
    script = re.sub(r"\$\{(?:pkgs\.\w+|vaultCli)\}/bin/", "", script)
    script = script.replace("${lib.escapeShellArg clientReissueMarker}", "force")
    script = script.replace("${lib.boolToString cfg.client.allowOffline}", '"$offline"')
    script = script.replace("${toString clientHubPkiCfg.renewBeforeSeconds}", '"$minimum"')
    script = re.sub(r"\$\{lib.escapeShellArg .*?\}(?=\s)", "test", script)
    script = script.replace("chown root:test", ":")

    def check(minimum, failure, offline=True):
        result = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script], cwd=tmp_path,
            env=dict(PATH=os.environ["PATH"], common_name="gc-09.intern", certificate="cert",
                     private_key="key", client_ca="ca", failure=failure, output_directory=".",
                     VAULT_AUTH_ERROR_CLASSIFIER=str(classifier), helper=str(HELPER),
                     ROLE_ID_FILE="role", SECRET_ID_FILE="secret", minimum=str(minimum), offline=str(offline).lower()),
            capture_output=True, text=True,
        )
        assert "test-only-sensitive" not in result.stderr
        assert not list(tmp_path.glob(".issue-*"))
        return result.returncode

    valid = case == "valid"
    assert (check(86400, "Vault is sealed") == 0) == valid
    assert (tmp_path / "renewal").exists() != valid
    if valid:
        assert check(604800, "rejected") != 0
        assert check(604800, "no-token", offline=False) != 0
        assert check(604800, "no-token") == 0
        assert not (tmp_path / "renewal").exists()
    assert (check(604800, "dial tcp: connection refused") == 0) == valid
    assert (tmp_path / "renewal").exists()
    if valid:
        assert check(604800, "Vault is sealed", offline=False) != 0
        assert check(604800, "permission denied") != 0
        assert check(604800, "x509: unknown authority") != 0
    marker = tmp_path / "force"
    marker.touch()
    assert check(86400, "Vault is sealed") != 0
    assert marker.exists()
    assert (check(86400, "issue") == 0) == valid
    assert marker.exists() != valid


@pytest.fixture(scope="module", params=["gc-02", "gc-05"])
def managed_hub_fetch(request):
    host = request.param
    script = eval_host(
        host, "roles.managed-secrets.customSecrets.lx_hub_source_node_secret.generator"
    )
    return script, eval_host(host, "luxnix.vault.client.allowOffline")


@pytest.mark.parametrize("mode", ["ok", "denied", "sealed", "unreachable"])
def test_managed_hub_fetch_refreshes_boot_token(tmp_path, managed_hub_fetch, mode):
    script, offline = managed_hub_fetch
    words = shlex.split(script)
    cli = tmp_path / "vault"
    cli.write_text(
        f"#!{sys.executable}\n"
        + """
import json, os, sys
with open(os.environ['TEST_CALLS'], 'a') as log:
    log.write(sys.argv[1] + '\\n')
mode = os.environ['TEST_MODE']
if sys.argv[1] == 'write':
    assert not os.environ.get('VAULT_TOKEN')
    assert json.load(sys.stdin) == {
        'role_id': 'test-only-role', 'secret_id': 'test-only-secret'}
    if mode != 'ok':
        print({'denied': 'invalid role or secret ID', 'sealed': 'Vault is sealed',
               'unreachable': 'dial tcp: connection refused'}[mode], file=sys.stderr)
        sys.exit(2)
    print('test-only-fresh')
else:
    assert sys.argv[1:3] == ['kv', 'get']
    if os.environ.get('VAULT_TOKEN') != 'test-only-fresh':
        print('permission denied', file=sys.stderr)
        sys.exit(2)
    print(json.dumps({'data': {'data': {'shared_secret': 'test-only-value'},
                              'metadata': {'version': 1}}}))
"""
    )
    cli.chmod(0o700)
    script = script.replace(words[words.index("--cli") + 1], str(cli))
    script = script.replace(
        words[words.index("--state-dir") + 1], str(tmp_path / "state")
    )
    for name, content in (("role", "test-only-role"), ("secret", "test-only-secret")):
        path = tmp_path / name
        path.write_text(content + "\n")
        field = "role_id" if name == "role" else "secret_id"
        script = script.replace(
            f"/etc/secrets/vault/hub-pki/approle_{field}", str(path)
        )
    target = tmp_path / "target"
    target.touch(mode=0o600)
    previous = tmp_path / "previous"
    previous.write_text("test-only-accepted")
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            f'vault() {{ {shlex.quote(str(cli))} "$@"; }};\n' + script,
        ],
        env=dict(
            {
                key: value
                for key, value in os.environ.items()
                if key != "LD_LIBRARY_PATH"
            },
            VAULT_TOKEN="test-only-expired",
            TARGET_FILE=str(target),
            SECRET_FILE=str(previous),
            TEST_MODE=mode,
            TEST_CALLS=str(tmp_path / "calls"),
        ),
        capture_output=True,
        text=True,
        timeout=30,
    )
    success = mode == "ok" or (offline and mode in ("sealed", "unreachable"))
    assert (result.returncode == 0) == success, result.stderr
    assert (tmp_path / "calls").read_text().splitlines()[0] == "write"
    assert previous.read_text() == "test-only-accepted"
    expected = (
        "test-only-value" if mode == "ok" else "test-only-accepted" if success else ""
    )
    assert target.read_text() == expected
    for sensitive in (
        "test-only-secret",
        "test-only-fresh",
        "test-only-value",
        "test-only-expired",
    ):
        assert sensitive not in result.stdout + result.stderr


@pytest.mark.parametrize("content", ["", " ", "line\nbreak", "single-line\n"])
def test_bootstrap_validates_token_before_publication(tmp_path, content):
    source = (ROOT / "modules/nixos/luxnix/vault/tools/auth.nix").read_text()
    validation = source[source.index('    token="$(<') : source.index('    chmod 0600 "$TMP_TOKEN"')]
    token = tmp_path / "input"
    token.write_text(content)
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", validation],
        env={"PATH": os.environ["PATH"], "TMP_TOKEN": str(token)},
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == (content == "single-line\n")
    assert not result.stdout
    if result.returncode:
        assert result.stderr.strip() == "ERROR: Invalid or empty Vault token."
