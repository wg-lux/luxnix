# Purpose: Apply exact study package pins from LuxNix inventory to the local registry.
# Command: lx-dtypes-kb-registry install-channel (one invocation per unique pin).
# Then, opt-in: lx-annotate-manage import_clinical_reference_data for each
# clinicalReferences entry, then import_study_preset for each importPresets entry.
{ ctx }:
let
  inherit (ctx)
    cfg
    lib
    pkgs
    effectiveRuntimePackage
    mkLxAnnotateAppService
    ;
  rollout = cfg.hub.studyPackageRollout;
  outbound = cfg.hub.outboundTransfer;
  appServices = import ../../../../../lib/module/application-services.nix { inherit lib; };
  packages = lib.unique (
    lib.concatLists (builtins.attrValues rollout.networks)
    ++ lib.concatMap (feature: lib.optionals feature.enable feature.packages) (
      builtins.attrValues rollout.features
    )
  );
  isRuntimePath =
    path:
    path != null && lib.hasPrefix "/" (toString path) && !lib.hasPrefix "/nix/store/" (toString path);
  pathHandle = path: if path == null then null else toString path;
  channelSources = pkgs.writeText "lx-study-package-channels.json" (
    builtins.toJSON {
      channels.${rollout.channel} = {
        kind = "https";
        base_url = rollout.baseUrl;
        ca_file = pathHandle outbound.caFile;
        client_cert_file = pathHandle outbound.clientCertificateFile;
        client_key_file = pathHandle outbound.clientKeyFile;
      };
    }
  );
  installPackage =
    { module, version }:
    lib.escapeShellArgs [
      "${effectiveRuntimePackage}/bin/lx-dtypes-kb-registry"
      "install-channel"
      "--registry"
      cfg.runtime.terminology.registryPath
      "--sources"
      channelSources
      "--channel"
      rollout.channel
      "--module"
      module
      "--version"
      version
    ];
  importPresets = lib.unique rollout.importPresets;
  unpinnedPresets = lib.filter (preset: !builtins.elem preset packages) importPresets;
  importPreset =
    { module, version }:
    lib.escapeShellArgs [
      "${effectiveRuntimePackage}/bin/lx-annotate-manage"
      "import_study_preset"
      "--module"
      module
      "--module-version"
      version
    ];
  clinicalReferences = lib.unique rollout.clinicalReferences;
  # The command plans first and fails with no rows changed on conflicts.
  # Never pass --adopt-existing: legacy adoption is a manual reviewed decision.
  projectClinicalReferences =
    { module, version }:
    lib.escapeShellArgs [
      "${effectiveRuntimePackage}/bin/lx-annotate-manage"
      "import_clinical_reference_data"
      "--module"
      module
      "--module-version"
      version
    ];
  writesDatabase = clinicalReferences != [ ] || importPresets != [ ];
  installPlan = pkgs.writeShellScript "lx-annotate-study-package-rollout" ''
    set -euo pipefail
    ${lib.concatMapStringsSep "\n" installPackage packages}
    ${lib.concatMapStringsSep "\n" projectClinicalReferences clinicalReferences}
    ${lib.concatMapStringsSep "\n" importPreset importPresets}
  '';
in
{
  assertions = [
    {
      assertion = !rollout.applyOnSwitch || packages != [ ];
      message = "LX-Annotate study package applyOnSwitch requires at least one package pin.";
    }
    {
      assertion =
        packages == [ ]
        || (
          rollout.baseUrl != null
          && isRuntimePath outbound.clientCertificateFile
          && isRuntimePath outbound.clientKeyFile
        );
      message = "LX-Annotate study package rollout requires an HTTPS channel and outbound hub certificate and key paths outside the Nix store.";
    }
    {
      assertion = unpinnedPresets == [ ];
      message = "LX-Annotate study package importPresets must also be network pins or pins of an enabled feature: ${
        lib.concatMapStringsSep ", " (preset: "${preset.module}==${preset.version}") unpinnedPresets
      }.";
    }
    {
      assertion = clinicalReferences == [ ] || packages != [ ];
      message = "LX-Annotate study package clinicalReferences require at least one package pin so the rollout unit exists.";
    }
  ];

  systemd.services.lx-annotate-study-package-rollout = lib.mkIf (packages != [ ]) (
    mkLxAnnotateAppService (
      appServices.installJob {
        command = installPlan;
        inherit (rollout) applyOnSwitch;
        restartTriggers = [
          effectiveRuntimePackage
          installPlan
        ];
      }
      // {
        description = "Install the declared LX-Annotate study package versions";
        after = [
          "network-online.target"
          "lx-dtypes-kb-bootstrap.service"
        ]
        # Preset and clinical projection write database rows and need the
        # migrated schema. load-base-data is a manual oneshot: order after it
        # when both run, but never pull it in (its --reconcile-legacy adopts
        # rows). Clinical closures project their own units (lx_units).
        ++ lib.optionals writesDatabase [
          "lx-annotate-migrate.service"
          "lx-annotate-load-base-data.service"
        ];
        wants = [ "network-online.target" ];
        requires = [
          "lx-dtypes-kb-bootstrap.service"
        ]
        ++ lib.optional writesDatabase "lx-annotate-migrate.service";
      }
    )
  );
}
