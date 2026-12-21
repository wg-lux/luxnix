{ pkgs, ... }:
let
  vpnSources = pkgs.linkFarm "luxnix-vpn-sources" {
    "lx_administration/wizard_vpn.py" = ../lx_administration/wizard_vpn.py;
    "lx_administration/utils/file_operations.py" = ../lx_administration/utils/file_operations.py;
  };
  vpnPython = pkgs.python3.withPackages (ps: [ ps.cryptography ]);
  vpnHelper = pkgs.writeShellScript "luxnix-vpn" ''
    export PATH=${
      pkgs.lib.makeBinPath [
        pkgs.systemd
        pkgs.iproute2
      ]
    }:/run/wrappers/bin:/run/current-system/sw/bin
    exec ${vpnPython}/bin/python3 -I -c '
    import sys
    sys.path.insert(0, "${vpnSources}")
    from lx_administration.wizard_vpn import privileged
    privileged(*sys.argv[1:])
    ' "$@"
  '';
  migrationPath = ''
    export PATH=${
      pkgs.lib.makeBinPath [
        pkgs.binutils
        pkgs.sbsigntool
        pkgs.age
        # migration-boot kexec: load the RAM runtime and pin its SSH host key.
        pkgs.kexec-tools
        pkgs.openssh
      ]
    }:$PATH
  '';
in
{
  # Configuration and validation
  check-secret-rotation.package = pkgs.zsh;
  check-secret-rotation.exec = ''${pkgs.uv}/bin/uv run python scripts/check-secret-rotation.py "$@"'';

  bnsc.package = pkgs.zsh;
  bnsc.exec = "devenv tasks run autoconf:generate";

  openbao-provision.package = pkgs.zsh;
  openbao-provision.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.bao_migration "$@"'';

  vault-bootstrap.package = pkgs.zsh;
  vault-bootstrap.exec = ''${pkgs.uv}/bin/uv run python scripts/bootstrap-lx-vault.py "$@"'';

  validate-admin-passwords.package = pkgs.zsh;
  validate-admin-passwords.exec = ''${pkgs.uv}/bin/uv run python scripts/validate-admin-passwords.py "$@"'';

  vault-site-preflight.package = pkgs.zsh;
  vault-site-preflight.exec = ''${pkgs.uv}/bin/uv run python scripts/vault/site_enrollment_preflight.py "$@"'';

  # Remote operations
  migration-boot.package = pkgs.zsh;
  migration-boot.exec = ''
    ${migrationPath}
    ${pkgs.uv}/bin/uv run python -m lx_administration.storage.migration_boot "$@"
  '';

  stage-migration-boot.package = pkgs.zsh;
  stage-migration-boot.exec = ''
    ANSIBLE_CONFIG=conf/connectivity-ansible.cfg ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-ansible-playbook.sh ansible/playbooks/migration-boot.yml \
      -i ansible/inventory/hosts.ini "$@"
  '';

  check-connectivity.package = pkgs.zsh;
  check-connectivity.exec = ''./scripts/check-connectivity.sh "$@"'';

  storage-migration-snapshot.package = pkgs.zsh;
  storage-migration-snapshot.exec = ''
    ANSIBLE_CONFIG=conf/connectivity-ansible.cfg ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-ansible-playbook.sh ansible/playbooks/storage-migration-snapshot.yml \
      -i ansible/inventory/hosts.ini "$@"
  '';

  storage-migration-backup.package = pkgs.zsh;
  storage-migration-backup.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.migration_backup "$@"'';

  storage-readiness.package = pkgs.zsh;
  storage-readiness.exec = ''
    ANSIBLE_CONFIG=conf/connectivity-ansible.cfg ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-ansible-playbook.sh ansible/playbooks/storage-readiness.yml \
      -i ansible/inventory/hosts.ini "$@"
  '';

  luxnix.package = pkgs.zsh;
  luxnix.exec = ''
    ${migrationPath}
    export PATH=${pkgs.easyrsa}/bin:$PATH
    LUXNIX_VPN_HELPER=${vpnHelper} LUXNIX_EDITOR=${pkgs.nano}/bin/nano LUXNIX_WIZARD=${
      pkgs.callPackage ../packages/lux-wizard { }
    }/bin/lux-wizard ${pkgs.uv}/bin/uv run python -m lx_administration.cli "$@"
  '';
  boot-storage-setup.package = pkgs.zsh;
  boot-storage-migration.package = pkgs.zsh;
  boot-storage-setup.exec = ''${migrationPath}${pkgs.uv}/bin/uv run python -m lx_administration.storage.boot_setup "$@"'';
  boot-storage-migration.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.boot_migration "$@"'';
  storage-recovery-custody.package = pkgs.zsh;
  storage-recovery-custody.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.recovery_custody "$@"'';

  credential-backup.package = pkgs.zsh;
  credential-backup.exec = ''
    backup_python="$(${pkgs.uv}/bin/uv run python -c 'import sys; print(sys.executable)')"
    exec sudo env PATH="${pkgs.age}/bin:${pkgs.git}/bin:${pkgs.nix}/bin:${pkgs.util-linux}/bin:${pkgs.getent}/bin:$PATH" \
      "$backup_python" -m lx_administration.storage.credential_backup "$@"
  '';

  lx-annotate-streamable-migration.package = pkgs.zsh;
  lx-annotate-streamable-migration.exec = ''./scripts/lx-annotate-streamable-migration.sh "$@"'';

  lx-annotate-study-rollout.package = pkgs.zsh;
  lx-annotate-study-rollout.exec = ''
    unset LUXNIX_STUDY_ROLLOUT_TTY
    if [[ -t 0 ]]; then
      export LUXNIX_STUDY_ROLLOUT_TTY="$(tty)"
    fi
    ANSIBLE_CONFIG="$PWD/conf/connectivity-ansible.cfg" ANSIBLE_HOST_KEY_CHECKING=True \
      LUXNIX_UV_BIN=${pkgs.uv}/bin/uv bash scripts/run-ansible-playbook.sh \
      ansible/playbooks/lx-annotate-study-rollout.yml -i ansible/inventory/hosts.ini "$@"
  '';

  run-ansible.package = pkgs.zsh;
  run-ansible.exec = ''
    LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-ansible-playbook.sh ansible/site.yml "$@"
  '';

  sync-secrets.package = pkgs.zsh;
  sync-secrets.exec = ''
    LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-ansible-playbook.sh \
      ansible/playbooks/deploy_secrets.yml "$@"
  '';

  rotate-admin-passwords.package = pkgs.zsh;
  rotate-admin-passwords.exec = ''
    ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-secret-playbook.sh ansible/playbooks/rotate_admin_passwords.yml "$@"
  '';

  rotate-hub-enrollment.package = pkgs.zsh;
  rotate-hub-enrollment.exec = ''
    ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-secret-playbook.sh ansible/playbooks/rotate_hub_enrollment.yml "$@"
  '';

  deploy-wildcard-certificate.package = pkgs.zsh;
  deploy-wildcard-certificate.exec = ''
    ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-secret-playbook.sh ansible/playbooks/deploy-wildcard-certificate.yml "$@"
  '';

  enroll-reachable-hub-sites.package = pkgs.zsh;
  enroll-reachable-hub-sites.exec = ''
    LUXNIX_UV_BIN=${pkgs.uv}/bin/uv bash scripts/enroll-reachable-hub-sites.sh "$@"
  '';

  deliver-hub-enrollment.package = pkgs.zsh;
  deliver-hub-enrollment.exec = ''
    ANSIBLE_HOST_KEY_CHECKING=True LUXNIX_UV_BIN=${pkgs.uv}/bin/uv \
      bash scripts/run-secret-playbook.sh ansible/playbooks/deliver_hub_enrollment.yml "$@"
  '';

  secure-boot-keys.package = pkgs.zsh;
  secure-boot-keys.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.secure_boot create-keys "$@"'';

  secure-boot-sign.package = pkgs.zsh;
  secure-boot-sign.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.secure_boot sign "$@"'';

  vault-migrate-local-key.package = pkgs.zsh;
  vault-migrate-local-key.exec = ''${pkgs.uv}/bin/uv run python scripts/vault/migrate_local_key.py "$@"'';

  # Safe route for every remote host activation (rollback watchdog, fresh-SSH ack).
  luxnix-release.package = pkgs.zsh;
  luxnix-release.exec = ''exec ${
    pkgs.callPackage ../packages/lux-assets { }
  }/bin/lux-assets release "$@"'';

  safe-switch.package = pkgs.zsh;
  safe-switch.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.safe_switch "$@"'';

  lx-annotate-monitor.package = pkgs.zsh;
  lx-annotate-monitor.exec = ''${pkgs.uv}/bin/uv run python scripts/lx-annotate-monitor.py "$@"'';

  lx-annotate-tunnel.package = pkgs.zsh;
  lx-annotate-tunnel.exec = ''${pkgs.uv}/bin/uv run python scripts/lx-annotate-tunnel.py "$@"'';

  # Agent and contributor sessions: one worktree per session (see docs/agent_context.md).
  agent-worktree.package = pkgs.bash;
  agent-worktree.exec = ''${pkgs.bash}/bin/bash scripts/agent-worktree.sh "$@"'';

  # SSH session management
  ssh-all.package = pkgs.zsh;
  ssh-all.exec = ''${pkgs.uv}/bin/uv run python scripts/tmux-inventory-session.py workspace "$@"'';

  init-server-ssh.package = pkgs.zsh;
  init-server-ssh.exec = ''${pkgs.uv}/bin/uv run python scripts/tmux-inventory-session.py monitor "$@"'';

  kill-server-ssh.package = pkgs.zsh;
  kill-server-ssh.exec = "tmux kill-session -t ssh-servers";

  conn-server-ssh.package = pkgs.zsh;
  conn-server-ssh.exec = "tmux attach-session -t ssh-servers";

  # Local storage
  storage-provision.package = pkgs.zsh;
  storage-provision.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.provision "$@"'';
  openbao-local.package = pkgs.zsh;
  openbao-local.exec = ''${pkgs.uv}/bin/uv run python -m lx_administration.storage.local_enrollment "$@"'';
  mount-persisting-storage.package = pkgs.zsh;
  mount-persisting-storage.exec = ''
    secretspec run --provider dotenv \
      uv run python scripts/storage/mount_persisting_storage.py
  '';
}
