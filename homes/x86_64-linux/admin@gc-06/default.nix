# /default.nix
_: {
  cli = {
    programs = {
      gh = {
        enable = true;
      };
      git = {
        allowedSigners = "SHA256:LNfWnvEthO0QL8DzUxtxHD4VnLxvCZWFmcDhZodk29o";
        email = "tlux14@googlemail.com";
        enable = true;
        userName = "maddonix";
      };
      claude-code = {
        enable = true;
      };
    };
  };
  desktops = {
    plasma = {
      enable = true;
    };
  };
  programs = {
    nixvim = {
      enable = false;
    };
  };
  luxnix = {
    generic-settings = {
      language = "english";
      configurationPath = "dev/luxnix";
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
