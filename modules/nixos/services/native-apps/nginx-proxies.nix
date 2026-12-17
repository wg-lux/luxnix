{
  lib,
  services,
  absolutePath,
  runtimeFile,
  validateNames,
  ...
}:
let
  inherit (lib) mkOption types;
in
{
  option = mkOption {
    apply = validateNames "proxy hostname" "[a-z0-9]([a-z0-9-]*[a-z0-9])?([.][a-z0-9]([a-z0-9-]*[a-z0-9])?)*";
    default = { };
    description = "TLS reverse proxies keyed by DNS hostname. Each forwards / to a loopback listener.";
    type = types.attrsOf (
      types.submodule {
        options = {
          port = mkOption {
            type = types.ints.between 1 65535;
            description = "HTTP backend port on 127.0.0.1.";
          };
          sslCertificate = mkOption {
            type = absolutePath;
            description = "Absolute TLS certificate chain path.";
          };
          sslCertificateKey = mkOption {
            type = runtimeFile;
            description = "TLS private key path outside the Nix store.";
          };
        };
      }
    );
  };
  render =
    proxies:
    lib.mkMerge (
      lib.mapAttrsToList (hostname: proxy: services.nginxServer (proxy // { inherit hostname; })) proxies
    );
}
