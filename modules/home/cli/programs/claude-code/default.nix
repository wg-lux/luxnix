{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.cli.programs.claude-code;
  # The Obsidian integration needs Claude Code 2.1.281 or newer; nixos-26.05
  # ships 2.1.223. Take the binary from the locked nixpkgs-unstable input so the
  # version moves only with `nix flake update nixpkgs-unstable`.
  unstablePkgs = import inputs.nixpkgs-unstable {
    system = pkgs.stdenv.hostPlatform.system;
    config.allowUnfree = true;
  };
  minimumVersion = "2.1.281";
in
{
  options.cli.programs.claude-code = with types; {
    enable = mkBoolOpt false "Whether or not to install Claude Code for this user.";
    package = mkPackageOpt unstablePkgs.claude-code "Claude Code package (at least ${minimumVersion}).";
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = versionAtLeast cfg.package.version minimumVersion;
        message = "cli.programs.claude-code.package is ${cfg.package.version}; the Obsidian integration needs ${minimumVersion} or newer.";
      }
    ];

    # Package only: settings, context, hooks and the like stay unset on purpose.
    # Setting them makes ~/.claude/settings.json or CLAUDE.md a read-only store
    # link, and Claude Code then cannot save permission answers or /config changes.
    programs.claude-code = {
      enable = true;
      inherit (cfg) package;
    };
  };
}
