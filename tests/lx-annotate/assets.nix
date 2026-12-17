# Exercise the real service factory and both installed application entry points.
let
  flake = builtins.getFlake ("git+file://" + toString ../..);
  inherit (flake.inputs.nixpkgs) lib;
  base = flake.nixosConfigurations.gc-02;
  publication =
    targets:
    let
      host =
        (base.extendModules {
          modules = [
            {
              services.luxnix.lxAnnotateLocal = {
                runtime.assets = {
                  vocabularySourceNodeKey = "sender";
                  vocabularyTargets = targets;
                  vocabularyPublishers.receiver = "receiver.intern";
                };
                remoteAccess.restrictToVpn.allowedClientCidrs = lib.mkForce [ "172.16.255.0/24" ];
                hub = {
                  nodeProvisioning = {
                    enable = lib.mkForce true;
                    nodes = lib.mkForce [
                      {
                        nodeKey = "sender";
                        role = "site_node";
                        displayName = "Local";
                      }
                      {
                        nodeKey = "receiver";
                        role = "central_hub";
                        displayName = "Hub";
                        baseUrl = "https://receiver.intern";
                        sharedSecretFile = "/run/credentials/receiver";
                      }
                      {
                        nodeKey = "second";
                        role = "site_node";
                        displayName = "Site";
                        baseUrl = "https://second.intern:443/endoreg-api/";
                      }
                    ];
                  };
                  transferApi = {
                    requireMtls = lib.mkForce true;
                    clientCaFile = lib.mkForce "/run/credentials/client-ca.pem";
                    crlTlsCaFile = lib.mkForce "/run/credentials/crl-ca.pem";
                    crlUrls = lib.mkForce [ "https://issuer.intern/crl" ];
                  };
                  outboundTransfer.caFile = lib.mkForce "/run/credentials/server-ca.pem";
                };
              };
            }
          ];
        }).config;
      cfg = host.services.luxnix.lxAnnotateLocal;
      web = host.systemd.services.lx-annotate;
      env = web.environment;
      vhost = host.services.nginx.virtualHosts.${cfg.django.hostname};
      ingress = prefix: vhost.locations."= /${prefix}/media/studies/vocabulary/receive/".extraConfig;
      allowed = builtins.fromJSON env.LX_DTYPES_STUDY_PUBLICATION_TARGETS;
      failed = builtins.filter (a: !a.assertion && lib.hasInfix "vocabulary" a.message) host.assertions;
    in
    assert !cfg.hub.transferApi.enable;
    assert env.ENDOREG_HUB_TRANSFER_REQUIRE_MTLS == "true";
    assert env.ENDOREG_HUB_TRANSFER_MTLS_META_KEY == "HTTP_X_CLIENT_CERT_VERIFIED";
    assert env.ENDOREG_HUB_TRANSFER_MTLS_META_VALUE == "SUCCESS";
    assert env.LX_ANNOTATE_HUB_EXPORT_REQUIRE_MTLS == "true";
    assert env.LX_ANNOTATE_HUB_EXPORT_CA_FILE == "/run/credentials/server-ca.pem";
    assert host.systemd.services ? luxnix-hub-crl-bootstrap;
    assert lib.hasInfix "ssl_verify_client optional" vhost.extraConfig;
    assert lib.hasInfix "if ($http_x_study_vocabulary_verified != \"\")" vhost.extraConfig;
    assert lib.all
      (prefix: vhost.locations."= /${prefix}/media/studies/vocabulary/receive/".recommendedProxySettings)
      [
        "api"
        "endoreg-api"
      ];
    assert lib.hasInfix "X-Study-Vocabulary-Verified \"\"" vhost.locations."/".extraConfig;
    assert env.LX_DTYPES_STUDY_PUBLICATION_SOURCE_NODE_KEY == "sender";
    assert builtins.fromJSON env.LX_STUDY_VOCABULARY_PUBLISHERS == [ "receiver" ];
    assert lib.all
      (
        prefix:
        lib.all (line: lib.hasInfix line (ingress prefix)) [
          "/run/luxnix-hub-crl/ready"
          "$ssl_client_verify != SUCCESS"
          "allow 172.16.255.0/24;"
          "deny all;"
          "receiver:CN=receiver.intern"
          "X-Client-Cert-Verified $ssl_client_verify"
          "X-Study-Vocabulary-Verified $ssl_client_verify"
        ]
      )
      [
        "api"
        "endoreg-api"
      ];
    if targets == [ "unknown" ] then
      assert failed != [ ];
      true
    else
      assert map (a: a.message) failed == [ ];
      assert
        allowed == {
          receiver = "https://receiver.intern";
        }
        // lib.optionalAttrs (targets == "allProvisioned") { second = "https://second.intern:443"; };
      true;
  fleet =
    (base.extendModules {
      modules = [ { services.luxnix.lxAnnotateLocal.runtime.assets.fleetTerminology = true; } ];
    }).config.systemd.services;
  pin = {
    name = "example";
    version = "1.0.0";
    source = "input";
    sha256 = builtins.hashString "sha256" "example";
  };
  inspect =
    mode:
    let
      wheel = mode == "wheel";
      host =
        (base.extendModules {
          modules = [
            {
              services.luxnix.lxAnnotateLocal.runtime = {
                mode = lib.mkForce mode;
                assets = {
                  applyOnSwitch = wheel;
                  studyVocabulary =
                    if wheel then
                      {
                        source = "site.yml";
                        inherit (pin) sha256;
                      }
                    else
                      null;
                  models = lib.optional wheel (
                    pin
                    // {
                      model_type = "classifier";
                      labelset = "classes";
                      labelset_version = 1;
                    }
                  );
                  dtypes = [ (pin // { importModelCatalog = wheel; }) ];
                };
              };
            }
          ];
        }).config;
      unit = host.systemd.services.lx-annotate-assets;
      web = host.systemd.services.lx-annotate;
    in
    assert (builtins.elem "multi-user.target" unit.wantedBy) == wheel;
    assert (builtins.elem "lx-annotate-assets.service" web.requires) == wheel;
    assert (builtins.elem "lx-annotate-assets.service" web.after) == wheel;
    assert (unit.environment ? LX_DTYPES_STUDY_VOCABULARY_PATH) == wheel;
    assert
      !wheel
      ||
        unit.environment.LX_DTYPES_STUDY_VOCABULARY_PATH
        == "${unit.environment.LX_DTYPES_TERMINOLOGY_IMPORT_ROOT}/lux-${pin.sha256}.yml";
    assert (builtins.elem "lx-annotate-master-key-check.service" unit.requires) == wheel;
    assert (builtins.elem "lx-annotate-migrate.service" unit.requires) == wheel;
    assert builtins.elem "lx-dtypes-kb-bootstrap.service" unit.requires;
    assert builtins.elem "lx-annotate-runtime-env.service" unit.requires;
    assert unit.serviceConfig.User == web.serviceConfig.User;
    assert
      unit.serviceConfig.WorkingDirectory
      == host.services.luxnix.lxAnnotateLocal.runtime.encryptedDataDir;
    assert unit.serviceConfig.EnvironmentFile == web.serviceConfig.EnvironmentFile;
    assert lib.hasInfix "lx-annotate-assets" (toString unit.serviceConfig.ExecStart);
    true;
in
assert !(base.config.systemd.services ? lx-annotate-assets);
assert !(base.config.systemd.services ? lux-terminology-job);
assert fleet.lux-terminology-job.wantedBy == [ ];
assert fleet.lux-terminology-job.serviceConfig.User == fleet.lx-annotate.serviceConfig.User;
assert
  fleet.lux-terminology-job.serviceConfig.EnvironmentFile
  == fleet.lx-annotate.serviceConfig.EnvironmentFile;
assert builtins.elem "-/var/lib/lux-terminology/current.env"
  fleet.lx-annotate.serviceConfig.EnvironmentFile;
assert publication "allProvisioned";
assert publication [ "receiver" ];
assert publication [ "unknown" ];
map inspect [
  "wheel"
  "repo"
]
