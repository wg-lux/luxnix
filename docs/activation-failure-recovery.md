# Activation failure recovery

**Schema version:** 1

**Scope:** NixOS activation failures involving NVIDIA CDI and Vault hub client certificates

## NVIDIA driver mismatch

### Evidence

- NVIDIA CDI reports 'Driver/library version mismatch'.
- The loaded NVIDIA module version differs from the incoming userspace driver.

### Inspect

- cat /sys/module/nvidia/version
- nvidia-smi
- readlink -f /run/current-system
- readlink -f /run/booted-system

**Prevention:** Shared GPU configuration checks the loaded module before activation. Stage driver changes for boot and reboot during maintenance. This also catches partial updates.

### Recovery

- Verify the target, reviewed revision, locked inputs, and clean source tree.
- Build and validate that configuration with the canonical workflows.
- With authorization, stage it using `nixos-rebuild boot` and reboot the host.
- Verify nvidia-smi and nvidia-container-toolkit-cdi-generator.service after boot.

**Caution:** Failed test activation may change `/run/current-system` without selecting that generation for boot. A reboot alone may not select it. Do not suppress CDI errors or unload in-use modules.

## Vault client certificate

### Evidence

- Renewal triggers fresh AppRole authentication.
- Failures are classified without logging raw Vault responses or credentials.

### Inspect

- luxnix-vault-enrollment-status
- journalctl -b -u luxnix-vault-issue-hub-client-certificate.service --no-pager

### Recovery by state

**`tls-trust-failed`:** Verify the configured CA and server leaf through the authenticated CA workflow.

**`vault-sealed`:** Ask the Vault custodian to unseal the server through the documented procedure.

**`vault-unreachable`:** Restore the configured VPN, DNS, and Vault connectivity.

**`auth-rejected`:** Use the documented site-specific AppRole recovery or rotation workflow.

**`vault-error`:** Inspect enrollment status; the error has not established a specific cause.

**Runbook:** [Vault hub machine enrollment](vault-hub-machine-enrollment.md)

**Complete:** After recovery, reissue the certificate and verify receiver acceptance. Source changes cannot repair expired or revoked credentials. Never bypass TLS or accept expired certificates.
