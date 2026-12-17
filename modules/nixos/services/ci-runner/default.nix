{
  config,
  lib,
  pkgs,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.services.luxnix.ciRunner;

  # The repository is public and the host may hold VPN keys, managed secrets and
  # clinical data. CI jobs therefore run in a NixOS container that sees none of
  # them: private network, no host bind mounts except the registration token,
  # no route to the VPN, the LAN or the host itself.
  containerName = "ci-runner";
  vethHost = "ve-${containerName}";
  tokenInContainer = "/run/luxnix-ci-runner/registration-token";

  # Destinations a job (or a fixed-output build it starts) must never reach.
  privateIpv4 = [
    "127.0.0.0/8"
    "10.0.0.0/8"
    "100.64.0.0/10"
    "169.254.0.0/16"
    "172.16.0.0/12"
    "192.168.0.0/16"
  ];
  privateIpv6 = [
    "::1/128"
    "fc00::/7"
    "fe80::/10"
  ];

  forwardChain = "luxnix-ci-fwd";
  buildChain = "luxnix-ci-nixbld";

  dropPrivate =
    cmd: chain: match: ranges:
    concatMapStringsSep "\n" (range: "${cmd} -w -A ${chain} ${match} -d ${range} -j REJECT") ranges;

  # Builds started by a job go through the host's nix-daemon. Fixed-output
  # derivations (downloads) run in the host network namespace, so restrict the
  # build users to DNS and public destinations.
  buildUserRules = cmd: ranges: ''
    ${cmd} -w -N ${buildChain} 2>/dev/null || ${cmd} -w -F ${buildChain}
    ${cmd} -w -D OUTPUT -m owner --gid-owner nixbld -j ${buildChain} 2>/dev/null || true
    ${cmd} -w -I OUTPUT 1 -m owner --gid-owner nixbld -j ${buildChain}
    ${cmd} -w -A ${buildChain} -p udp --dport 53 -j RETURN
    ${cmd} -w -A ${buildChain} -p tcp --dport 53 -j RETURN
    ${dropPrivate cmd buildChain "" ranges}
    ${cmd} -w -A ${buildChain} -j RETURN
  '';

  removeChain = cmd: hook: match: chain: ''
    ${cmd} -w -D ${hook} ${match} -j ${chain} 2>/dev/null || true
    ${cmd} -w -F ${chain} 2>/dev/null || true
    ${cmd} -w -X ${chain} 2>/dev/null || true
  '';
in
{
  options.services.luxnix.ciRunner = with types; {
    enable = mkBoolOpt false "Run a self-hosted GitHub Actions runner in an isolated container.";
    url = mkOpt str "https://github.com/wg-lux/luxnix" "Repository the runner registers with.";
    name = mkOpt str config.networking.hostName "Runner name shown on GitHub.";
    labels = mkOpt (listOf str) [
      "luxnix"
    ] "Labels added to self-hosted, Linux and X64. Workflows select the runner with them.";
    registrationTokenFile =
      mkOpt str "/var/lib/luxnix-ci-runner/registration-token"
        "Host path of the one-time GitHub registration token (root, 0600). The container starts only when it exists.";
    externalInterface = mkOpt str "" "Host interface that carries the container's internet traffic.";
    hostAddress = mkOpt str "10.231.0.1" "Host side of the container link.";
    localAddress = mkOpt str "10.231.0.2" "Container side of the container link.";
    nameservers = mkOpt (listOf str) [
      "9.9.9.9"
      "149.112.112.112"
    ] "Public DNS resolvers used inside the container; internal resolvers are unreachable by design.";
    memoryMax = mkOpt str "10G" "Hard memory limit of the container.";
    cpuWeight = mkOpt int 50 "CPU weight of the container relative to host services (default 100).";
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.externalInterface != "";
        message = "services.luxnix.ciRunner.externalInterface must name the host's internet interface.";
      }
      {
        assertion = !config.networking.nftables.enable;
        message = "services.luxnix.ciRunner isolates the container with iptables rules; it does not support nftables yet.";
      }
    ];

    systemd.tmpfiles.rules = [
      "d ${dirOf cfg.registrationTokenFile} 0700 root root -"
    ];

    networking.nat = {
      enable = true;
      internalInterfaces = [ vethHost ];
      inherit (cfg) externalInterface;
    };

    networking.firewall = {
      # Nothing from the container reaches the host itself.
      extraCommands = ''
        iptables -w -I nixos-fw 1 -i ${vethHost} -j nixos-fw-log-refuse

        iptables -w -N ${forwardChain} 2>/dev/null || iptables -w -F ${forwardChain}
        iptables -w -D FORWARD -j ${forwardChain} 2>/dev/null || true
        iptables -w -I FORWARD 1 -j ${forwardChain}
        iptables -w -A ${forwardChain} -o ${vethHost} -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
        iptables -w -A ${forwardChain} -o ${vethHost} -j DROP
        ${dropPrivate "iptables" forwardChain "-i ${vethHost}" privateIpv4}
        iptables -w -A ${forwardChain} -i ${vethHost} -o ${cfg.externalInterface} -j ACCEPT
        iptables -w -A ${forwardChain} -i ${vethHost} -j DROP
        # NAT turns on IPv4 forwarding; this host must not route between LAN and VPN.
        iptables -w -A ${forwardChain} -i ${cfg.externalInterface} -o tun+ -j DROP
        iptables -w -A ${forwardChain} -i tun+ -o ${cfg.externalInterface} -j DROP
        iptables -w -A ${forwardChain} -j RETURN

        ${buildUserRules "iptables" privateIpv4}
        ${buildUserRules "ip6tables" privateIpv6}
      '';
      extraStopCommands = ''
        ${removeChain "iptables" "FORWARD" "" forwardChain}
        ${removeChain "iptables" "OUTPUT" "-m owner --gid-owner nixbld" buildChain}
        ${removeChain "ip6tables" "OUTPUT" "-m owner --gid-owner nixbld" buildChain}
      '';
    };

    containers.${containerName} = {
      autoStart = true;
      privateNetwork = true;
      privateUsers = "pick";
      inherit (cfg) hostAddress localAddress;
      bindMounts.${tokenInContainer} = {
        hostPath = cfg.registrationTokenFile;
        isReadOnly = true;
      };

      config = _: {
        system.stateVersion = config.system.stateVersion;
        networking = {
          useHostResolvConf = mkForce false;
          inherit (cfg) nameservers;
          firewall.enable = true;
        };
        services.resolved.enable = false;
        nix.settings.experimental-features = [
          "nix-command"
          "flakes"
        ];

        services.github-runners.${cfg.name} = {
          enable = true;
          inherit (cfg) url name;
          tokenFile = tokenInContainer;
          # One registration, then the runner keeps only its own credential.
          # No personal access token is stored anywhere.
          tokenType = "registration";
          ephemeral = false;
          replace = true;
          extraLabels = cfg.labels;
          extraPackages = with pkgs; [
            git
            nix
            gnutar
            gzip
            xz
            curl
            jq
            python3
          ];
        };
      };
    };

    systemd.services."container@${containerName}" = {
      unitConfig.ConditionPathExists = cfg.registrationTokenFile;
      serviceConfig = {
        MemoryMax = cfg.memoryMax;
        CPUWeight = cfg.cpuWeight;
      };
    };
  };
}
