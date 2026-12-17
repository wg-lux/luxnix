{ config, lib, ... }:
with lib;
with lib.luxnix;
let
  cfg = config.cli.programs.claude-code;
in
{
  options.cli.programs.claude-code = with types; {
    enable = mkBoolOpt false "Whether or not to install Claude Code for this user.";
  };

  config = mkIf cfg.enable {
    # Package only: settings, context, hooks and the like stay unset on purpose.
    # Setting them makes ~/.claude/settings.json or CLAUDE.md a read-only store
    # link, and Claude Code then cannot save permission answers or /config changes.
    programs.claude-code.enable = true;
  };
}
