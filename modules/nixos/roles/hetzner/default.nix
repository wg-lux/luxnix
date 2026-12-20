{
  lib,
  config,
  ...
}:
let
  cfg = config.roles.hetzner;
  adminUserName = config.user.admin.name;
in
{
  options.roles.hetzner = {
    enable = lib.mkEnableOption "common configuration for Hetzner cloud servers";

    bootstrapAuthorizedKeys = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQCzx1++LopfWjjt7ZQDtqBvtu89+7YsPnkC+18BV35Vt983ve2nB1ZyE0WN5Xl3jnBvZ/a+tYeWnArSh6+ywe97Jt9+YxdJRuf9F9JdiTAVKW4H9S1UwWb42rh4rM0yJoGL1dWpXRIu2e2kXDw3a4P4VYkqTeFhMSeovaLVDZ4sGCm2KkSr7SsrNs5Xydb34yOPLb7SyVd5hVYWnCqR3QEFFooShDETE83I9ThfW8JqWWpi1ApO9BJboj91pE4RwymsHcHgD4K/OP6ul/HMUPAGuJZjsgokhcb+1WK4dcTrtnRG8FHJaz2gcYL0wvIwncwPhxVLLDMXsWwxo8PO+eKJ hetzner-main"
      ];
      description = ''
        Public keys granted admin SSH access so the server can be managed over
        its public address before it is reachable through the VPN.
      '';
    };

    publicSsh = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Accept SSH on every interface. services.ssh only opens port 22 on the
        VPN interface; a fresh cloud server has no VPN yet, and h-01 is itself
        the VPN server. Disable once the host is managed over the VPN.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    # Hetzner cloud VMs: NetworkManager (enabled by the common role) needs
    # systemd-resolved to reliably propagate DHCP-supplied DNS to resolv.conf.
    # Without this, DNS resolution fails after first boot even though routing works.
    services.resolved = {
      enable = true;
      settings.Resolve = {
        DNSSEC = "false"; # Hetzner upstreams don't validate DNSSEC
        FallbackDNS = [
          "1.1.1.1"
          "8.8.8.8"
        ];
      };
    };
    networking.networkmanager.dns = lib.mkDefault "systemd-resolved";

    # Hetzner VMs are managed remotely via Ansible; wheel members need
    # passwordless sudo so playbooks can escalate to root without a TTY.
    security.sudo = {
      wheelNeedsPassword = false;
      execWheelOnly = true;
      extraConfig = "Defaults lecture = never";
    };

    # Root never logs in (services.ssh sets PermitRootLogin = "no").
    users.users.root.hashedPassword = "!";
    users.users.${adminUserName}.openssh.authorizedKeys.keys = cfg.bootstrapAuthorizedKeys;

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.publicSsh [ 22 ];
  };
}
