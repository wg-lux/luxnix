# Purpose: Verify and register pinned local assets without changing active versions.
# Command: lux-assets apply starts the installed LX-Annotate Django entrypoint.
{ ctx }:
let
  inherit (ctx)
    cfg
    lib
    pkgs
    effectiveRuntimePackage
    mkLxAnnotateAppService
    runtimeDataRootPath
    ;
  inherit (cfg.runtime.assets)
    models
    dtypes
    applyOnSwitch
    fleetTerminology
    studyVocabulary
    ;
  hasVocabulary = studyVocabulary != null;
  enabled = models != [ ] || dtypes != [ ] || hasVocabulary;
  uniquePins =
    pins:
    lib.allUnique (
      map (p: [
        p.name
        p.version
      ]) pins
    );
  helper = pkgs.callPackage ../../../../../packages/lux-assets { };
  appServices = import ../../../../../lib/module/application-services.nix { inherit lib; };
  plan = pkgs.writeText "lx-assets.json" (
    builtins.toJSON {
      root = runtimeDataRootPath;
      inherit models dtypes studyVocabulary;
    }
  );
  bridge = ../../../../../packages/lux-assets/bridge.py;
  command = pkgs.writeShellScript "lx-annotate-assets" ''
    exec ${effectiveRuntimePackage}/bin/lx-annotate-manage shell --command ${lib.escapeShellArg ''
      import json
      exec(compile(open("${bridge}").read(), "${bridge}", "exec"))
      deploy(json.loads(Path("${plan}").read_text()), "${helper}/bin/lux-assets")
    ''}
  '';
  fleet = pkgs.writeShellScriptBin "lux-terminology" ''
    export PATH=${
      lib.makeBinPath [
        pkgs.curl
        pkgs.systemd
      ]
    }
    exec ${pkgs.python3}/bin/python -I ${../../../../../packages/lux-assets/terminology.py} \
      ${helper}/bin/lux-assets ${lib.escapeShellArg cfg.django.hostname} \
      ${lib.escapeShellArg ctx.publicSslCertificatePath} \
      ${lib.escapeShellArg cfg.runtime.terminology.importRoot} "$@"
  '';
  dependencies =
    lib.optional (models != [ ]) "lx-annotate-master-key-check.service"
    ++ lib.optional (lib.any (pin: pin.importModelCatalog) dtypes) "lx-annotate-migrate.service"
    ++ lib.optional (dtypes != [ ]) "lx-dtypes-kb-bootstrap.service";
in
{
  assertions = [
    {
      assertion = !fleetTerminology || (!hasVocabulary && dtypes == [ ]);
      message = "Choose one owner for terminology and vocabulary, fleet releases or static asset pins.";
    }
    {
      assertion = !hasVocabulary || applyOnSwitch;
      message = "A pinned study vocabulary requires runtime.assets.applyOnSwitch.";
    }
    {
      assertion = !(cfg.runtime.extraEnvironment ? LX_DTYPES_STUDY_VOCABULARY_PATH);
      message = "Use runtime.assets.studyVocabulary to select a reviewed vocabulary pin.";
    }
    {
      assertion = !applyOnSwitch || enabled;
      message = "LX-Annotate asset reconciliation needs at least one pinned asset.";
    }
    {
      assertion = uniquePins models && uniquePins dtypes;
      message = "Each LX-Annotate asset name and version may be declared only once per kind.";
    }
  ];
  environment.systemPackages = lib.optional enabled helper ++ lib.optional fleetTerminology fleet;
  systemd.services = {
    lux-terminology-job = lib.mkIf fleetTerminology (mkLxAnnotateAppService {
      description = "Validate or register a reviewed public terminology release";
      wantedBy = [ ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = pkgs.writeShellScript "lux-terminology-job" ''
          exec ${effectiveRuntimePackage}/bin/lx-annotate-manage shell --command ${lib.escapeShellArg ''
            import json
            exec(compile(open("${bridge}").read(), "${bridge}", "exec"))
            terminology_release(json.loads(Path("/var/lib/lux-terminology/request.json").read_text()), "${helper}/bin/lux-assets")
          ''}
        '';
      };
    });
    lx-annotate = lib.mkMerge [
      (lib.mkIf fleetTerminology {
        serviceConfig.EnvironmentFile = lib.mkForce ctx.applicationEnvFiles;
      })
      (lib.mkIf hasVocabulary {
        requires = [ "lx-annotate-assets.service" ];
        after = [ "lx-annotate-assets.service" ];
        restartTriggers = [ studyVocabulary.sha256 ];
      })
    ];
    lx-annotate-assets = lib.mkIf enabled (
      mkLxAnnotateAppService (
        appServices.installJob {
          inherit command applyOnSwitch;
          restartTriggers = [ command ];
        }
        // {
          description = "Verify pinned EndoReg models, lx-dtypes packages and study vocabulary";
          requires = dependencies;
          after = dependencies ++ [ "lx-annotate-study-package-rollout.service" ];
        }
      )
    );
  };
}
