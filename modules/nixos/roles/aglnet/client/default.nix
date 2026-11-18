{
  lib,
  pkgs,
  config,
  ...
}:

with lib;
let
  cfg = config.roles.aglnet.client;
  network = config.luxnix.generic-settings.network;
  dnsAddress = network.hosts.${network.serviceHosts.openvpn}.ip-vpn;

  # defaultBackupNameservers = ["8.8.8.8" "1.1.1.1"];
  defaultPort = 1194;
  defaultProtocol = "TCP";
  defaultProtocolLc = "tcp";
  defaultDomain = "vpn.endo-reg.net";

  defaultUpdateResolvConf = false;

  defaultDev = "tun";

  # defaultSubnetSuffix = "32";
  defaultKeepalive = "10 1200";
  defaultCipher = "AES-256-GCM";
  defaultVerbosity = "3";
  defaultNoBind = true;

  defaultCaPath = "/etc/openvpn/ca.pem";
  defaultTlsAuthPath = "/etc/openvpn/tls.pem";
  defaultServerCertPath = "/etc/openvpn/crt.crt";
  defaultServerKeyPath = "/etc/openvpn/key.key";
  # defaultDhPath = "/etc/identity/openvpn/dh.pem";

  # defaultClientConfigDir = "/etc/openvpn/ccd";
  # defaultTopology = "subnet";

  defaultAutostart = true;
  defaultRestartAfterSleep = true;
  defaultResolvRetry = "infinite";

  defaultPersistKey = true;
  defaultPersistTun = true;

  # defaultClientToClient = true;

in
{
  options.roles.aglnet.client = {
    enable = mkEnableOption "Enable aglnet-host openvpn configuration";

    networkName = mkOption {
      type = types.str;
      default = "aglnet";
      description = "The network name for the vpn";
    };

    mainDomain = mkOption {
      type = types.str;
      default = defaultDomain;
      description = "The main domain for the vpn";
    };

    port = mkOption {
      type = types.int;
      default = defaultPort;
      description = "Port for the VPN";
    };

    protocol = mkOption {
      type = types.str;
      default = defaultProtocol;
      description = "Protocol for the VPN";
    };

    protocolLc = mkOption {
      type = types.str;
      default = defaultProtocolLc;
      description = "Lowercase protocol for the VPN";
    };

    noBind = mkOption {
      type = types.bool;
      default = defaultNoBind;
      description = "Whether to add 'nobind' to config.";
    };

    restartAfterSleep = mkOption {
      type = types.bool;
      default = defaultRestartAfterSleep;
      description = "Restart VPN after sleep";
    };

    autoStart = mkOption {
      type = types.bool;
      default = defaultAutostart;
      description = "Autostart VPN on boot";
    };

    updateResolvConf = mkOption {
      type = types.bool;
      default = defaultUpdateResolvConf;
      description = "Update resolv.conf with VPN nameservers";
    };

    resolvRetry = mkOption {
      type = types.str;
      default = defaultResolvRetry;
      description = "Resolv retry for the VPN";
    };

    dev = mkOption {
      type = types.str;
      default = defaultDev;
      description = "Device for the VPN";
    };

    subnet = mkOption {
      type = types.str;
      default = config.roles.aglnet.host.subnet;
      description = "Subnet for the VPN";
    };

    subnetIntern = mkOption {
      type = types.str;
      default = config.roles.aglnet.host.subnetIntern;
      description = "Subnet intern for the VPN";
    };

    localDomain = mkOption {
      type = types.str;
      default = config.roles.aglnet.host.localDomain;
      description = "Local domain accepted from the VPN server";
    };

    keepalive = mkOption {
      type = types.str;
      default = defaultKeepalive;
      description = "Keepalive for the VPN";
    };

    cipher = mkOption {
      type = types.str;
      default = defaultCipher;
      description = "Cipher for the VPN";
    };

    verbosity = mkOption {
      type = types.str;
      default = defaultVerbosity;
      description = "Verbosity for the VPN";
    };

    caPath = mkOption {
      type = types.str;
      default = defaultCaPath;
      description = "Path to CA certificate";
    };

    tlsAuthPath = mkOption {
      type = types.str;
      default = defaultTlsAuthPath;
      description = "Path to TLS auth key";
    };

    serverCertPath = mkOption {
      type = types.str;
      default = defaultServerCertPath;
      description = "Path to server certificate";
    };

    serverKeyPath = mkOption {
      type = types.str;
      default = defaultServerKeyPath;
      description = "Path to server key";
    };

    persistKey = mkOption {
      type = types.bool;
      default = defaultPersistKey;
      description = "Persist key for the VPN";
    };

    persistTun = mkOption {
      type = types.bool;
      default = defaultPersistTun;
      description = "Persist tun for the VPN";
    };

    restartOnSwitch = mkOption {
      type = types.bool;
      default = true;
      description = ''
        Restart the VPN client at the end of every `nixos-rebuild switch`/`test`,
        inside the same privileged activation, so a rebuild that resets
        routes, firewall rules or DNS does not leave the host unreachable
        over the VPN until someone runs `systemctl restart` manually.
        Skipped during boot, where the regular unit start already applies.
      '';
    };
  };

  config = mkIf cfg.enable {
    environment = {
      systemPackages = with pkgs; [
        openvpn
      ];
    };
    #
    systemd.tmpfiles.rules = [
      # TODO (aglnet owner): replace the broad users group after inventory
      # declares the operators that require OpenVPN configuration access.
      "d /etc/openvpn 0750 admin users -"
    ];

    # switch-to-configuration re-starts every active target on each switch.
    # A oneshot without RemainAfterExit is inactive after it ran, so starting
    # multi-user.target runs it again at the end of every switch/test, under
    # the same root activation as the rebuild itself.
    systemd.services."openvpn-${cfg.networkName}-post-switch" =
      mkIf (cfg.restartOnSwitch && cfg.autoStart)
        {
          description = "Restart OpenVPN ${cfg.networkName} after a configuration switch";
          wantedBy = [ "multi-user.target" ];
          after = [ "openvpn-${cfg.networkName}.service" ];
          serviceConfig.Type = "oneshot";
          script = ''
            state="$(${pkgs.systemd}/bin/systemctl is-system-running || true)"
            case "$state" in
              initializing|starting)
                echo "Boot in progress (system state: $state); not restarting openvpn-${cfg.networkName}.service"
                exit 0
                ;;
            esac
            echo "Configuration switch detected; restarting openvpn-${cfg.networkName}.service"
            # --no-block: the unit is Type=notify with infinite resolv-retry, so a
            # blocking restart could stall the switch while the VPN server is down.
            ${pkgs.systemd}/bin/systemctl restart --no-block "openvpn-${cfg.networkName}.service"
          '';
        };

    services.openvpn =
      let
        config = ''
          client
          proto ${cfg.protocolLc}
          dev ${cfg.dev}
          remote ${cfg.mainDomain} ${toString cfg.port}

          resolv-retry ${cfg.resolvRetry}
          ${if cfg.noBind then "nobind" else ""}
          ${if cfg.persistKey then "persist-key" else ""}
          ${if cfg.persistTun then "persist-tun" else ""}

          ca ${cfg.caPath}  
          tls-auth ${cfg.tlsAuthPath} 1
          cert ${cfg.serverCertPath}
          key ${cfg.serverKeyPath}
          cipher ${cfg.cipher}

          # Route only VPN subnet through tunnel
          route-nopull
          route ${cfg.subnet} ${cfg.subnetIntern}

          # Allow server to push specific routes and DNS settings
          pull-filter accept "route ${cfg.subnet}"
          pull-filter accept "route ${dnsAddress}"
          pull-filter accept "route ${network.nginx.vpnIp}"
          pull-filter accept "dhcp-option DNS"
          pull-filter accept "dhcp-option DOMAIN ${cfg.localDomain}"
          pull-filter accept "dhcp-option DOMAIN-ROUTE ${cfg.localDomain}"
          pull-filter accept "dhcp-option DOMAIN-SEARCH ${cfg.localDomain}"

          remote-cert-tls server
          verb ${cfg.verbosity}      
        '';

      in
      {
        inherit (cfg) restartAfterSleep;

        servers = {
          "${cfg.networkName}" = {
            inherit config;
            inherit (cfg) autoStart updateResolvConf;
          };
        };
      };

  };

}
