{
  lib,
  config,
  ...
}:
with lib;
let
  cfg = config.roles.postgres.main;

  postgresqlPort = config.services.postgresql.settings.port;

  adminAuthKeys = config.users.users.${config.user.admin.name}.openssh.authorizedKeys.keys;
  allAuthKeys = adminAuthKeys ++ cfg.additionalPostgresAuthKeys;

in
{
  options.roles.postgres.main = {
    enable = mkEnableOption "main internal postgres configuration";

    listen_addresses = mkOption {
      type = types.str;
      default = "localhost,127.0.0.1,${config.luxnix.generic-settings.vpnIp}";
    };

    additionalPostgresAuthKeys = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Additional authorized keys for postgres user";
    };

  };

  config = mkIf cfg.enable {
    # VPN only: postgres listens on localhost and the VPN address and must
    # never be reachable from a public interface.
    networking.firewall.interfaces.${config.services.ssh.network.vpnInterface}.allowedTCPPorts = [
      postgresqlPort
    ];
    services.luxnix.postgresql.listen_addresses = cfg.listen_addresses;

    # Allow SSH Access for postgres user
    users.users = {
      postgres = {
        openssh.authorizedKeys.keys = allAuthKeys;
      };
    };

  };
}
