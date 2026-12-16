{
  config,
  lib,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.cli.programs.gh;
in
{
  options.cli.programs.gh = with types; {
    enable = mkBoolOpt false "Whether or not to enable the GitHub CLI.";
  };

  config = mkIf cfg.enable {
    programs.gh = {
      enable = true;
      # Home Manager owns the git config read-only; declare the credential helper here
      # instead of letting `gh auth login` try to write it.
      gitCredentialHelper.enable = true;
      settings.git_protocol = "https";
    };
  };
}
