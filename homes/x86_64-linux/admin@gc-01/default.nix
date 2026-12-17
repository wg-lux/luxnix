# /default.nix
_: {
  cli = {
    programs = {
      gh = {
        enable = true;
      };
      git = {
        allowedSigners = "";
        enable = true;
      };
    };
  };
  desktops = {
    plasma = {
      enable = true;
    };
  };
  luxnix = {
    generic-settings = {
      language = "english";
      enable = true;
      hostPlatform = "x86_64-linux";
    };
  };
  roles = {
    development = {
      enable = true;
    };
    video = {
      enable = true;
    };
    gpu = {
      enable = true;
    };
    social = {
      enable = true;
    };
  };

  home.stateVersion = "23.11";
}
