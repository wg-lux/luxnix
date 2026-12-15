{ lib }:
let
  mkDjangoOptions = import ../../lib/django-options.nix { inherit lib; };
in
mkDjangoOptions {
  defaults = {
    hostname = "localhost";
    useHttps = true;
    sslCertificatePath = null;
    sslKeyPath = null;
    djangoAllowedHosts = [
      "localhost"
      "127.0.0.1"
    ];
    djangoDebug = false;
    djangoSecretKeyFile = "/etc/secrets/vault/django_secret_key";
    logLevel = "INFO";
    maxRequestSize = "100M";
    timeZone = "UTC";
    language = "en-us";
    settingsProfile = "prod";
    settingsModule = null;
    djangoEnv = null;
    dataDir = "data";
    confDir = "conf";
    confTemplateDir = "conf_template";
    djangoModule = "lx_annotate";
    assetDir = "tests/assets";
    httpProtocol = "https";
    baseUrl = null;
    staticUrl = "static";
    mediaUrl = "/media/";
    runVideoTests = false;
    skipExpensiveTests = true;
    extraSettings = { };
  };

  logLevelType = lib.types.enum [
    "DEBUG"
    "INFO"
    "WARNING"
    "ERROR"
    "CRITICAL"
  ];

  httpProtocolType = lib.types.enum [
    "http"
    "https"
  ];
}
// {
  corsAllowedOrigins = lib.mkOption {
    type = lib.types.nullOr (lib.types.listOf lib.types.str);
    default = null;
    description = "Override the origins derived by LX-Annotate from its HTTPS hostname.";
  };
}
