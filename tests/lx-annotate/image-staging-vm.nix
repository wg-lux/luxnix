# Opt-in execution against an actual reviewed application archive. Synthetic data only.
{
  archive,
  archiveSha256,
  imageId,
}:
let
  flake = builtins.getFlake ("git+file://" + toString ../..);
  pkgs = import flake.inputs.nixpkgs { system = "x86_64-linux"; };
  root = "/srv/lx-stage";
  secrets = "${root}/secrets";
in
pkgs.testers.runNixOSTest {
  name = "lx-annotate-image-staging";
  nodes.machine = { lib, ... }: {
    imports = [ ../../modules/nixos/services/lx-annotate-local/image-staging.nix ];
    virtualisation = {
      memorySize = 6144;
      diskSize = 24000;
      cores = 4;
    };
    users = {
      users.endoreg-service-user = {
        isSystemUser = true;
        uid = 400;
        group = "endoreg";
      };
      groups.endoreg.gid = 400;
      groups.sensitive.gid = 401;
    };
    environment.systemPackages = [
      pkgs.cryptsetup
      pkgs.e2fsprogs
      pkgs.util-linux
      pkgs.python3
      pkgs.curl
    ];
    environment.etc."lx-image-stage.env".text = "";
    services.postgresql = {
      enable = true;
      enableTCPIP = true;
      ensureDatabases = [ "lx_stage" ];
      ensureUsers = [
        {
          name = "lx_stage";
          ensureDBOwnership = true;
        }
      ];
      # Disposable test VM only. Production database TLS/auth is unchanged.
      authentication = lib.mkForce "local all all trust\nhost all all 127.0.0.1/32 trust\n";
    };
    services.luxnix.lxAnnotateImageStaging = {
      enable = true;
      inherit archive archiveSha256 imageId;
      group = "endoreg";
      supplementaryGroups = [ "sensitive" ];
      dataDir = "${root}/data";
      staticDir = "${root}/static";
      readOnlyPaths = [ secrets ];
      environmentFile = "/etc/lx-image-stage.env";
      requires = [ "postgresql.service" ];
      after = [ "postgresql.service" ];
      storagePreflight = pkgs.writeShellScript "verify-test-encrypted-storage" ''
        set -eu
        ${pkgs.cryptsetup}/bin/cryptsetup status lx-stage >/dev/null
        test "$(${pkgs.util-linux}/bin/findmnt -n -o SOURCE --target ${root}/data)" = /dev/mapper/lx-stage
        test "$(${pkgs.coreutils}/bin/stat -c %u ${root}/data)" = 400
      '';
      environment = {
        DJANGO_ALLOWED_HOSTS = "127.0.0.1";
        DJANGO_CSRF_TRUSTED_ORIGINS = "https://127.0.0.1";
        DJANGO_CORS_ALLOWED_ORIGINS = "https://127.0.0.1";
        DJANGO_DB_HOST = "127.0.0.1";
        DJANGO_DB_PORT = "5432";
        DJANGO_DB_NAME = "lx_stage";
        DJANGO_DB_USER = "lx_stage";
        DJANGO_DB_SSLMODE = "disable";
        DJANGO_SECRET_KEY_FILE = "${secrets}/DJANGO_SECRET_KEY";
        DJANGO_DB_PASSWORD_FILE = "${secrets}/DJANGO_DB_PASSWORD";
        DJANGO_KEYCLOAK_CLIENT_SECRET_FILE = "${secrets}/DJANGO_KEYCLOAK_CLIENT_SECRET";
        DJANGO_SALT_FILE = "${secrets}/DJANGO_SALT";
        LX_ANNOTATE_MASTER_KEY_FILE = "${secrets}/LX_ANNOTATE_MASTER_KEY";
        NGINX_PROTECTED_MEDIA_URL = "/protected_media/";
        KEYCLOAK_BASE_URL = "https://127.0.0.1:1";
        DJANGO_KEYCLOAK_SERVER_URL = "https://127.0.0.1:1";
        OIDC_VERIFY_SSL = "true";
      };
    };
    systemd.services.lx-annotate-image-web.wantedBy = lib.mkForce [ ];
  };
  testScript = ''
    start_all()
    machine.wait_for_unit("postgresql.service")
    machine.succeed("mkdir -p ${root}/data ${root}/static ${secrets}")
    # The host storage gate must fail before any application migration.
    machine.fail("systemctl start lx-annotate-image-prepare.service")
    machine.succeed("truncate -s 512M /var/lib/lx-stage.luks; head -c 32 /dev/urandom > /run/lx-stage.key; chmod 600 /run/lx-stage.key")
    machine.succeed("cryptsetup luksFormat --batch-mode --key-file /run/lx-stage.key /var/lib/lx-stage.luks")
    machine.succeed("cryptsetup open --key-file /run/lx-stage.key /var/lib/lx-stage.luks lx-stage")
    machine.succeed("mkfs.ext4 /dev/mapper/lx-stage; mount /dev/mapper/lx-stage ${root}/data; chown 400:400 ${root}/data ${root}/static")
    machine.succeed("python - <<'PY'\nimport base64, os, secrets\nfrom pathlib import Path\nroot=Path('${secrets}')\nfor name in ['DJANGO_SECRET_KEY','DJANGO_DB_PASSWORD','DJANGO_KEYCLOAK_CLIENT_SECRET','DJANGO_SALT','LX_ANNOTATE_MASTER_KEY']:\n p=root/name\n p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() if name == 'LX_ANNOTATE_MASTER_KEY' else secrets.token_hex(32))\n p.chmod(0o600)\n os.chown(p,400,400)\np=root/'group-readable'\np.write_text('synthetic-group-check')\np.chmod(0o640)\nos.chown(p,0,401)\nPY")
    machine.succeed("systemctl reset-failed lx-annotate-image-prepare; systemctl start lx-annotate-image-web", timeout=900)
    machine.wait_for_unit("lx-annotate-image-web.service")
    machine.succeed("test $(podman exec lx-annotate-image-web id -u) = 400")
    machine.succeed("podman exec lx-annotate-image-web cat ${secrets}/group-readable")
    machine.fail("podman exec lx-annotate-image-web sh -c 'echo forbidden > ${secrets}/forbidden'")
    machine.succeed("test $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8118/) = 301")
    machine.succeed("test $(curl -s -o /dev/null -w '%{http_code}' -H 'X-Forwarded-Proto: https' http://127.0.0.1:8118/) = 302")
    machine.succeed("test -s ${root}/static/.vite/manifest.json")
    machine.succeed("systemctl stop lx-annotate-image-web")
    machine.fail("podman container exists lx-annotate-image-web")
    machine.succeed("systemctl start lx-annotate-image-web")
    machine.wait_for_unit("lx-annotate-image-web.service")
    machine.succeed("systemctl stop lx-annotate-image-web")
  '';
}
