{
  config,
  lib,
  pkgs,
  ...
}:
# Static, dependency-free LX package channel (contract lx-package-channel/1).
# Nginx serves channel.json and content-addressed package ZIPs read-only to
# site nodes that present a valid hub mTLS client certificate. Publication is
# an operator command on the host; the channel has no upload API.
let
  cfg = config.services.luxnix.lxPackageChannel;
  hubApi = config.services.luxnix.lxAnnotateLocal.hub.transferApi;
  hubApiEnabled = config.services.luxnix.lxAnnotateLocal.enable && hubApi.enable;

  publisherSource = pkgs.runCommand "lx-package-channel-publisher" { } ''
    mkdir -p "$out"
    cp ${./publish.py} "$out/publish.py"
    cp ${../../../../lx_administration/utils/file_operations.py} "$out/channel_file_operations.py"
  '';
  publisher = pkgs.writeShellScriptBin "lx-package-channel-publish" ''
    set -euo pipefail
    exec ${pkgs.python3}/bin/python3 -I -B ${publisherSource}/publish.py \
      --root ${lib.escapeShellArg cfg.root} \
      --channel ${lib.escapeShellArg cfg.channelName} \
      "$@"
  '';

  absolute = path: path != null && lib.hasPrefix "/" path;
  readOnlyLocation = ''
    limit_except GET {
      deny all;
    }
  '';
in
{
  options.services.luxnix.lxPackageChannel = {
    enable = lib.mkEnableOption "the static, mTLS-protected LX package channel";

    channelName = lib.mkOption {
      type = lib.types.str;
      default = config.networking.hostName;
      defaultText = lib.literalExpression "config.networking.hostName";
      description = "Channel identity written to channel.json, e.g. gs-02.";
    };

    root = lib.mkOption {
      type = lib.types.str;
      default = "/var/lib/lx-package-channel";
      description = ''
        Channel directory holding channel.json and packages/. Only the
        publisher command (run as root) writes here; Nginx reads it.
      '';
    };

    serverName = lib.mkOption {
      type = lib.types.str;
      description = "TLS server name covered by certificateFile, e.g. gs-02.intern.";
    };

    allowedClientCidrs = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ config.luxnix.generic-settings.vpnSubnet ];
      defaultText = lib.literalExpression "[ config.luxnix.generic-settings.vpnSubnet ]";
      description = ''
        Client address ranges Nginx accepts in addition to the mandatory
        client certificate. The listener binds all IPv4 addresses so a late
        VPN interface cannot stop Nginx; the firewall opens the port only on
        firewallInterfaces.
      '';
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 9444;
      description = "HTTPS port of the channel listener.";
    };

    firewallInterfaces = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "tun0" ];
      description = "Interfaces on which the channel port is opened.";
    };

    certificateFile = lib.mkOption {
      type = lib.types.str;
      description = "Runtime TLS server certificate path managed by the host PKI.";
    };

    certificateKeyFile = lib.mkOption {
      type = lib.types.str;
      description = "Runtime TLS server key path managed by the host PKI.";
    };

    clientCaFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = if hubApiEnabled then toString hubApi.clientCaFile else null;
      defaultText = lib.literalExpression "hub transfer API client CA when enabled";
      description = "CA that issued the site nodes' hub client certificates.";
    };

    clientCrlFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = if hubApiEnabled then hubApi.clientCrlFile else null;
      defaultText = lib.literalExpression "hub transfer API CRL when enabled";
      description = "CRL for clientCaFile; revoked site nodes cannot fetch packages.";
    };

    crlReadyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = if hubApiEnabled then "/run/luxnix-hub-crl/ready" else null;
      defaultText = lib.literalExpression "hub CRL readiness gate when enabled";
      description = ''
        File that exists only while the CRL is fresh. When set, the channel
        answers 503 without it, matching the hub transfer API gate.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = builtins.match "[a-z0-9][a-z0-9-]{0,62}" cfg.channelName != null;
        message = "services.luxnix.lxPackageChannel.channelName must be a lowercase host-style name.";
      }
      {
        assertion =
          absolute cfg.root && !(lib.hasPrefix "/tmp" cfg.root) && !(lib.hasPrefix "/nix/store" cfg.root);
        message = "services.luxnix.lxPackageChannel.root must be an absolute persistent path outside /tmp and /nix/store.";
      }
      {
        assertion = builtins.match "[A-Za-z0-9.-]+" cfg.serverName != null;
        message = "services.luxnix.lxPackageChannel.serverName must be a hostname.";
      }
      {
        assertion =
          cfg.allowedClientCidrs != [ ]
          && lib.all (
            cidr: cidr != "0.0.0.0/0" && builtins.match "[0-9.]+/[0-9]+" cidr != null
          ) cfg.allowedClientCidrs;
        message = "services.luxnix.lxPackageChannel.allowedClientCidrs must list specific IPv4 CIDRs, not 0.0.0.0/0.";
      }
      {
        assertion = absolute cfg.certificateFile && absolute cfg.certificateKeyFile;
        message = "services.luxnix.lxPackageChannel requires absolute certificateFile and certificateKeyFile.";
      }
      {
        assertion = absolute cfg.clientCaFile && absolute cfg.clientCrlFile;
        message = "services.luxnix.lxPackageChannel requires mTLS: set absolute clientCaFile and clientCrlFile (defaults come from the enabled hub transfer API).";
      }
      {
        assertion = cfg.crlReadyFile == null || absolute cfg.crlReadyFile;
        message = "services.luxnix.lxPackageChannel.crlReadyFile must be absolute when set.";
      }
      {
        assertion = cfg.firewallInterfaces != [ ];
        message = "services.luxnix.lxPackageChannel.firewallInterfaces must name at least one interface; the channel is never opened globally.";
      }
    ];

    environment.systemPackages = [ publisher ];

    systemd.tmpfiles.settings."10-lx-package-channel" = {
      ${cfg.root}.d = {
        user = "root";
        group = "root";
        mode = "0755";
      };
      "${cfg.root}/packages".d = {
        user = "root";
        group = "root";
        mode = "0755";
      };
    };

    services.nginx = {
      enable = true;
      virtualHosts."lx-package-channel" = {
        inherit (cfg) serverName;
        onlySSL = true;
        listen = [
          {
            addr = "0.0.0.0";
            inherit (cfg) port;
            ssl = true;
          }
        ];
        sslCertificate = cfg.certificateFile;
        sslCertificateKey = cfg.certificateKeyFile;
        inherit (cfg) root;
        extraConfig = ''
          ssl_verify_client on;
          ssl_client_certificate ${cfg.clientCaFile};
          ssl_crl ${cfg.clientCrlFile};
          # Resumed sessions could keep a verification result from before a
          # CRL refresh; force a fresh handshake verification.
          ssl_session_cache off;
          ssl_session_tickets off;
          autoindex off;
          server_tokens off;
          add_header X-Content-Type-Options nosniff always;
          ${lib.concatMapStrings (cidr: "allow ${cidr};\n") cfg.allowedClientCidrs}
          deny all;
        ''
        + lib.optionalString (cfg.crlReadyFile != null) ''
          if (!-f ${cfg.crlReadyFile}) {
            return 503;
          }
        '';
        locations = {
          "= /channel.json".extraConfig = readOnlyLocation + ''
            default_type application/json;
            add_header Cache-Control "no-cache" always;
            add_header X-Content-Type-Options nosniff always;
          '';
          # nginx reads "{" as the start of a block: a regex with braces must be quoted.
          "~ \"^/packages/[a-f0-9]{64}\\.zip$\"".extraConfig = readOnlyLocation + ''
            default_type application/zip;
            add_header Cache-Control "public, max-age=31536000, immutable" always;
            add_header X-Content-Type-Options nosniff always;
          '';
          "/".extraConfig = "return 404;";
        };
      };
    };

    networking.firewall.interfaces = lib.genAttrs cfg.firewallInterfaces (_: {
      allowedTCPPorts = [ cfg.port ];
    });
  };
}
