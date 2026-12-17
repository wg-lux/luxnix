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
        email = "peter.kowalczyk21@gmail.com";
        userName = "PeterKczyk";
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
  };

  home.stateVersion = "23.11";
}
