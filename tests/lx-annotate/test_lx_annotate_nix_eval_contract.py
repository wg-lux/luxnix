from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import os
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from typing import Any

from nix_eval_helpers import (
    REPO_ROOT,
    eval_json as _nix_eval_expr_json,
    eval_result as _nix_eval_expr_result,
)

SERVICE_DIR = REPO_ROOT / "modules/nixos/services/lx-annotate-local"
SCRIPTS_NIX = SERVICE_DIR / "scripts.nix"
SCRIPTS_ENV_NIX = SERVICE_DIR / "scripts/env.nix"
STORAGE_RELIEF_NIX = SERVICE_DIR / "scripts/storage-relief.nix"
CONFIG_NIX = SERVICE_DIR / "config.nix"
DEV_OVERLOAD_GUARD_NIX = (
    REPO_ROOT / "modules/nixos/luxnix/dev-overload-guard/default.nix"
)


def _option_source() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((SERVICE_DIR / "options").glob("*.nix"))
    )


def test_runtime_dependency_metadata_is_not_taken_from_source_inputs() -> None:
    result = _nix_eval_expr_json("""
      let
        flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        lib = flake.inputs.nixpkgs.lib;
        inspect = mode: let
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [ {
              services.luxnix.lxAnnotateLocal.runtime.mode = lib.mkForce mode;
            } ];
          }).config;
          retired = [
            "ENDOREG_FEATURE_REGISTRY_REVISION"
            "ENDOREG_FEATURE_REGISTRY_SOURCE_VERSION"
            "ENDOREG_RUNTIME_ENDOREG_DB_VERSION"
          ];
          staleKeys = env: lib.intersectLists retired (builtins.attrNames env);
        in {
          application = staleKeys cfg.services.lx-annotate.extraEnv;
          units = lib.filterAttrs (_: keys: keys != [])
            (lib.mapAttrs (_: unit: staleKeys unit.environment) cfg.systemd.services);
        };
      in {
        independentInput = flake.inputs ? endoreg-db;
        wheel = inspect "wheel";
        package = inspect "repo";
      }
    """)
    assert result == {
        "independentInput": False,
        "wheel": {"application": [], "units": {}},
        "package": {"application": [], "units": {}},
    }


def test_automatic_media_cleanup_is_enabled_on_every_application_host() -> None:
    hosts = _nix_eval_expr_json("""
      let
        flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        lib = flake.inputs.nixpkgs.lib;
        hosts = lib.filterAttrs (_: host:
          host.config.services.luxnix.lxAnnotateLocal.enable
        ) flake.nixosConfigurations;
      in lib.mapAttrs (_: host: {
        enabled = host.config.services.luxnix.lxAnnotateLocal.runtime.automaticMediaCleanup;
        worker = host.config.systemd.services.lx-annotate-celery-worker.environment.UPLOAD_JOB_SOURCE_REAPER_APPLY_ENABLED;
        scheduler = host.config.systemd.services.lx-annotate-celery-beat.environment.UPLOAD_JOB_SOURCE_REAPER_APPLY_ENABLED;
      }) hosts
    """)
    assert hosts
    assert "gc-02" in hosts and "gs-02" in hosts
    for host, values in hosts.items():
        assert values == {"enabled": True, "worker": "true", "scheduler": "true"}, host


def test_automatic_media_cleanup_can_be_explicitly_disabled() -> None:
    value = _nix_eval_expr_json("""
      let
        flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        host = flake.nixosConfigurations.gc-02.extendModules {
          modules = [{ services.luxnix.lxAnnotateLocal.runtime.automaticMediaCleanup = false; }];
        };
      in host.config.systemd.services.lx-annotate-celery-worker.environment.UPLOAD_JOB_SOURCE_REAPER_APPLY_ENABLED
    """)
    assert value == "false"


def _service_source() -> str:
    return CONFIG_NIX.read_text(encoding="utf-8") + "\n" + "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((SERVICE_DIR / "subservices").rglob("*.nix"))
    )


@lru_cache(maxsize=None)
def _gc_02_tls_contract() -> dict[str, Any]:
    return _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = flake.nixosConfigurations.gc-02.config;
          lxCfg = cfg.services.luxnix.lxAnnotateLocal;
          mcpNginxVhost = cfg.services.nginx.virtualHosts."wg-lux-mcp.local";
        in {
          hostname = lxCfg.django.hostname;
          baseUrl = lxCfg.django.baseUrl;
          httpProtocol = lxCfg.django.httpProtocol;
          useHttps = lxCfg.django.useHttps;
          nginxVirtualHosts = builtins.attrNames cfg.services.nginx.virtualHosts;
          mcpVhost = {
            forceSSL = mcpNginxVhost.forceSSL;
            certificate = toString mcpNginxVhost.sslCertificate;
            proxyPass = mcpNginxVhost.locations."/".proxyPass;
          };
          publicCertPath = toString cfg.services.luxnix.lxSsl.publicCertPath;
          generatorScript =
            builtins.readFile (
              lib.removeSuffix " "
                cfg.systemd.services."generate-lx-ssl".serviceConfig.ExecStart
            );
          acceptanceScript =
            builtins.readFile cfg.systemd.services."lx-annotate-acceptance".serviceConfig.ExecStart;
        }
        """
    )


@lru_cache(maxsize=None)
def _gc_02_contract() -> dict[str, Any]:
    return _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = flake.nixosConfigurations.gc-02.config;
          lxCfg = cfg.services.luxnix.lxAnnotateLocal;
          envList = env: lib.mapAttrsToList (name: value: "${name}=${toString value}") env;
          masterKeySecret = cfg.roles.managed-secrets.customSecrets.lx_annotate_master_key_local or null;
          defaultWorkerConfig =
            cfg.systemd.services."lx-annotate-celery-worker".serviceConfig
            // {
              Environment = envList cfg.systemd.services."lx-annotate-celery-worker".environment;
            };
          pipelineWorkerConfig =
            cfg.systemd.services."lx-annotate-celery-pipeline-worker".serviceConfig
            // {
              Environment = envList cfg.systemd.services."lx-annotate-celery-pipeline-worker".environment;
            };
          inferenceWorkerConfig =
            cfg.systemd.services."lx-annotate-celery-inference-worker".serviceConfig
            // {
              Environment = envList cfg.systemd.services."lx-annotate-celery-inference-worker".environment;
            };
          trainingWorkerConfig =
            cfg.systemd.services."lx-annotate-celery-training-worker".serviceConfig
            // {
              Environment = envList cfg.systemd.services."lx-annotate-celery-training-worker".environment;
            };
        in {
          topLevelDrv = cfg.system.build.toplevel.drvPath;
          tmpfiles = cfg.systemd.tmpfiles.rules;
          runtimeArtifact = {
            wheelPath = toString lxCfg.runtime.wheelPath;
            packageVersion = lxCfg.runtime.packageVersion;
          };
          bootServiceConfig =
            cfg.systemd.services.lx-annotate.serviceConfig
            // {
              Environment = envList cfg.systemd.services.lx-annotate.environment;
            };
          wheelBootstrap = {
            migrate = cfg.systemd.services."lx-annotate-migrate".serviceConfig;
            loadBaseData = cfg.systemd.services."lx-annotate-load-base-data".serviceConfig;
            bootAfter = cfg.systemd.services.lx-annotate.after;
            bootRequires = cfg.systemd.services.lx-annotate.requires;
          };
          celeryServices = {
            default = defaultWorkerConfig;
            pipeline = pipelineWorkerConfig;
            inference = inferenceWorkerConfig;
            training = trainingWorkerConfig;
          };
          keyRecovery = {
            autoGenerateMasterKey = lxCfg.runtime.autoGenerateMasterKey;
            autoGeneratedMasterKeyFilePath = toString lxCfg.runtime.autoGeneratedMasterKeyFilePath;
            masterKeyFile = toString lxCfg.runtime.masterKeyFile;
            managedSecret = masterKeySecret;
            dataRecovery = {
              enable = lxCfg.dataRecovery.enable;
              serviceConfig = cfg.systemd.services."lx-annotate-data-recovery".serviceConfig;
              before = cfg.systemd.services."lx-annotate-data-recovery".before;
            };
            bootRequires = cfg.systemd.services.lx-annotate.requires;
            migrateAfter = cfg.systemd.services."lx-annotate-migrate".after;
          };
          masterKeyCheck = {
            serviceConfig = cfg.systemd.services."lx-annotate-master-key-check".serviceConfig;
            after = cfg.systemd.services."lx-annotate-master-key-check".after;
            requires = cfg.systemd.services."lx-annotate-master-key-check".requires;
            bootAfter = cfg.systemd.services.lx-annotate.after;
            bootRequires = cfg.systemd.services.lx-annotate.requires;
          };
          workerOrganization = {
            workerLimits = lxCfg.runtime.workerLimits;
            workerPools = lxCfg.runtime.workerPools;
            workerModes = {
              inference = lxCfg.runtime.inferenceWorker.mode;
              training = lxCfg.runtime.trainingWorker.mode;
            };
            services = {
              maintenance = defaultWorkerConfig;
              pipeline = pipelineWorkerConfig;
              inference = inferenceWorkerConfig;
              training = trainingWorkerConfig;
            };
          };
          frameExtractionWorkerRemoved = {
            serviceExists = builtins.hasAttr "lx-annotate-celery-frame-extraction-worker" cfg.systemd.services;
            timerExists = builtins.hasAttr "lx-annotate-celery-frame-extraction-worker" cfg.systemd.timers;
            queueEnv = builtins.hasAttr "CELERY_FRAME_EXTRACTION_QUEUE" cfg.systemd.services."lx-annotate-celery-worker".environment;
          };
          localRedis = {
            redis = {
              inherit (cfg.services.redis.servers."lx-annotate") enable port bind openFirewall appendOnly appendFsync;
            };
            bootAfter = cfg.systemd.services.lx-annotate.after;
            bootWants = cfg.systemd.services.lx-annotate.wants;
            workerAfter = cfg.systemd.services."lx-annotate-celery-worker".after;
            workerWants = cfg.systemd.services."lx-annotate-celery-worker".wants;
            workerRequires = cfg.systemd.services."lx-annotate-celery-worker".requires;
            fileWatcherAfter = cfg.systemd.services.lx-annotate-filewatcher.after;
            fileWatcherRequires = cfg.systemd.services.lx-annotate-filewatcher.requires;
            celeryBroker = cfg.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
          };
          fileWatcherServiceConfig =
            cfg.systemd.services.lx-annotate-filewatcher.serviceConfig
            // {
              Environment = envList cfg.systemd.services.lx-annotate-filewatcher.environment;
            };
          fileWatcherPath = {
            wantedBy = cfg.systemd.paths.lx-annotate-filewatcher.wantedBy;
            pathConfig = cfg.systemd.paths.lx-annotate-filewatcher.pathConfig;
          };
          fileMover = let
            runtimeDataDir = lxCfg.runtime.encryptedDataDir;
            resolveRuntimeDataPath = path:
              let
                pathString = toString path;
              in
              if lib.hasPrefix "/" pathString then
                pathString
              else if pathString == "data" then
                runtimeDataDir
              else if lib.hasPrefix "data/" pathString then
                "${runtimeDataDir}/${lib.removePrefix "data/" pathString}"
              else
                "${runtimeDataDir}/${pathString}";
          in {
            enable = cfg.services.luxnix.fileMover.enable;
            sourcePaths = {
              video = cfg.roles.endoreg-client.paths.videoInputDir;
              report = cfg.roles.endoreg-client.paths.pdfInputDir;
            };
            serviceConfig = cfg.systemd.services.move-my-files.serviceConfig;
            transcodeVideoCommand =
              cfg.services.luxnix.fileMover.videoTranscodeFallback.command;
            transcodeEnvironmentScript =
              cfg.services.luxnix.fileMover.videoTranscodeFallback.environmentScript;
            path = {
              wantedBy = cfg.systemd.paths.move-my-files.wantedBy;
              pathConfig = cfg.systemd.paths.move-my-files.pathConfig;
            };
            resolvedIntakeDirs = {
              importRoot = resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot;
              video = "${resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot}/video_import";
              report = "${resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot}/report_import";
              preanonymized = "${resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot}/preanonymized_import";
              sap = "${resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot}/sap_import";
              moverStaging = "${resolveRuntimeDataPath lxCfg.runtime.intakeDirs.importRoot}/.move-my-files-staging";
            };
          };
          intakeDirs = lxCfg.runtime.intakeDirs;
          acceptanceServiceConfig = cfg.systemd.services."lx-annotate-acceptance".serviceConfig;
          devOverloadGuard = {
            guard = cfg.luxnix.devOverloadGuard;
            service = cfg.systemd.services.luxnix-dev-overload-guard.serviceConfig;
            timer = cfg.systemd.timers.luxnix-dev-overload-guard.timerConfig;
            packages = builtins.map (pkg: pkg.name) cfg.environment.systemPackages;
          };
        }
        """
    )


@lru_cache(maxsize=None)
def _live_host_contract() -> dict[str, Any]:
    return _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          gc02 = flake.nixosConfigurations.gc-02.config;
          gcHosts = {
            "gc-02" = gc02;
            "gc-04" = flake.nixosConfigurations.gc-04.config;
            "gc-05" = flake.nixosConfigurations.gc-05.config;
            "gc-06" = flake.nixosConfigurations.gc-06.config;
            "gc-07" = flake.nixosConfigurations.gc-07.config;
            "gc-08" = flake.nixosConfigurations.gc-08.config;
            "gc-09" = flake.nixosConfigurations.gc-09.config;
            "gc-10" = flake.nixosConfigurations.gc-10.config;
          };
          gs01 = flake.nixosConfigurations.gs-01.config;
          gs02 = flake.nixosConfigurations.gs-02.config;
          envList = env: flake.inputs.nixpkgs.lib.mapAttrsToList (name: value: "${name}=${toString value}") env;
          gs01Training = gs01.systemd.services."lx-annotate-celery-training-worker";
          gs02HostName = gs02.services.luxnix.lxAnnotateLocal.django.hostname;
        in {
          gs01Training = {
            redisUrl =
              gs01.services.luxnix.lxAnnotateLocal.runtime.externalServices.redisUrl;
            database = gs01.services.luxnix.lxAnnotateLocal.database;
            trainingWorker = gs01.services.luxnix.lxAnnotateLocal.runtime.trainingWorker;
            wantedBy = gs01Training.wantedBy;
            restart = gs01Training.serviceConfig.Restart;
            execStart = gs01Training.serviceConfig.ExecStart;
            readWritePaths = gs01Training.serviceConfig.ReadWritePaths;
            tmpfiles = gs01.systemd.tmpfiles.rules;
          };
          gs01Broker = {
            redis = {
              inherit (gs01.services.redis.servers."lx-annotate") enable port bind openFirewall appendOnly save;
              dir = gs01.services.redis.servers."lx-annotate".settings.dir;
            };
            redisUrl = gs01.services.luxnix.lxAnnotateLocal.runtime.externalServices.redisUrl;
            celeryBroker = gs01.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
          };
          deploymentRoles = {
            laptopRole = gc02.services.luxnix.lxAnnotateLocal.runtime.deploymentRole;
            laptopEnvironment = envList gc02.systemd.services.lx-annotate-filewatcher.environment;
            serverRole = gs02.services.luxnix.lxAnnotateLocal.runtime.deploymentRole;
            serverHubEnable = gs02.services.luxnix.lxAnnotateLocal.hub.enable;
            serverRequireMtls = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.requireMtls;
          };
          hubTransfer = {
            hostName = gs02HostName;
            sslCertificatePath = toString gs02.services.luxnix.lxAnnotateLocal.django.sslCertificatePath;
            nginxCertificate = toString gs02.services.nginx.virtualHosts.${gs02HostName}.sslCertificate;
            nginxCertificateKey = toString gs02.services.nginx.virtualHosts.${gs02HostName}.sslCertificateKey;
            role = gs02.services.luxnix.lxAnnotateLocal.runtime.deploymentRole;
            hubEnable = gs02.services.luxnix.lxAnnotateLocal.hub.enable;
            transferEnable = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.enable;
            requireSecure = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.requireSecureTransport;
            requireMtls = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.requireMtls;
            clientCaFile = toString gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.clientCaFile;
            recipientPrivateKeyFiles = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles;
            maxUploadBytes = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.maxUploadBytes;
            httpTimeoutSeconds = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.httpTimeoutSeconds;
            transferLocationExtraConfig = gs02.services.nginx.virtualHosts.${gs02HostName}.locations."/api/media/hub/transfers/".extraConfig;
            redis = {
              inherit (gs02.services.redis.servers."lx-annotate") enable port bind openFirewall appendOnly save settings;
            };
            celeryBrokerUrl = gs02.systemd.services.lx-annotate.environment.CELERY_BROKER_URL;
            celeryBroker = gs02.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
            provisionedNodeKeys = map
              (node: node.nodeKey)
              gs02.services.luxnix.lxAnnotateLocal.hub.nodeProvisioning.nodes;
            bootEnvironment = envList gs02.systemd.services.lx-annotate.environment;
            nginxExtraConfig = gs02.services.nginx.virtualHosts.${gs02HostName}.extraConfig;
            vaultEnabled = gs02.services.vault.enable;
            vaultStorageBackend = gs02.services.vault.storageBackend;
            vaultAddress = gs02.services.vault.address;
            vaultServerCaFile = toString gs02.luxnix.vault.server.caCertFile;
            vaultServerCertFile = toString gs02.luxnix.vault.server.tlsCertFile;
            vaultManagedTls = gs02.luxnix.vault.server.managedTls;
            vaultManagedTlsExecStart =
              gs02.systemd.services.luxnix-vault-managed-server-tls.serviceConfig.ExecStart;
            vaultManagedTlsExecStartPost =
              gs02.systemd.services.luxnix-vault-managed-server-tls.serviceConfig.ExecStartPost;
            vaultManagedTlsBefore =
              gs02.systemd.services.luxnix-vault-managed-server-tls.before;
            vaultManagedTlsRequiredBy =
              gs02.systemd.services.luxnix-vault-managed-server-tls.requiredBy;
            database = gs02.services.luxnix.lxAnnotateLocal.database;
            vaultFirewallPorts = gs02.networking.firewall.interfaces.tun0.allowedTCPPorts;
            caPublisherExecStart = gs02.systemd.services.luxnix-vault-publish-hub-client-ca.serviceConfig.ExecStart;
          };
          siteTransfer = {
            outbound = gc02.services.luxnix.lxAnnotateLocal.hub.outboundTransfer;
            # fetchSecretScript is a function and cannot be serialized to JSON.
            vaultClient = builtins.removeAttrs gc02.luxnix.vault.client [ "fetchSecretScript" ];
            nodeProvisioning = gc02.services.luxnix.lxAnnotateLocal.hub.nodeProvisioning;
            workerRequires = gc02.systemd.services."lx-annotate-celery-hub-transfer-worker".requires;
            hubVpnAliases = gc02.networking.hosts."172.16.255.22";
            certificateIssuerEnvironmentFile =
              gc02.systemd.services.luxnix-vault-issue-hub-client-certificate.serviceConfig.EnvironmentFile;
            workerEnvironment = envList gc02.systemd.services."lx-annotate-celery-hub-transfer-worker".environment;
          };

          siteTransfers = builtins.mapAttrs (hostName: cfg: {
            evaluatedHostName = cfg.networking.hostName;
            role = cfg.services.luxnix.lxAnnotateLocal.runtime.deploymentRole;
            runtimeMode = cfg.services.luxnix.lxAnnotateLocal.runtime.mode;
            outbound = cfg.services.luxnix.lxAnnotateLocal.hub.outboundTransfer;
            nodeKeys = map
              (node: node.nodeKey)
              cfg.services.luxnix.lxAnnotateLocal.hub.nodeProvisioning.nodes;
            hubPkiEnable = cfg.luxnix.vault.client.hubPki.enable;
            hubPkiCommonName = cfg.luxnix.vault.client.hubPki.commonName;
            vaultAddress = cfg.luxnix.vault.client.address;
            vaultAuthMethod = cfg.luxnix.vault.client.auth.method;
            vaultVpnAliases = cfg.networking.hosts."172.16.255.22";
            tmpfiles = cfg.systemd.tmpfiles.rules;
            workerEnvironment = envList cfg.systemd.services."lx-annotate-celery-hub-transfer-worker".environment;
          }) gcHosts;

          centralHub = {
            role = gs02.services.luxnix.lxAnnotateLocal.runtime.deploymentRole;
            hubEnable = gs02.services.luxnix.lxAnnotateLocal.hub.enable;
            transferEnable = gs02.services.luxnix.lxAnnotateLocal.hub.transferApi.enable;
          };
        }
        """
    )


@lru_cache(maxsize=None)
def _gc_02_extended_contracts() -> dict[str, Any]:
    return _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          gc02 = flake.nixosConfigurations.gc-02;
          envList = env: lib.mapAttrsToList (name: value: "${name}=${toString value}") env;
          runtimeLimitsCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.limits = {
                  memoryHigh = "5G";
                  memoryMax = "9G";
                  cpuQuota = "650%";
                };
              })
            ];
          }).config;
          workerLimitsCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.workerLimits = {
                  memoryHigh = "2G";
                  memoryMax = "4G";
                  cpuQuota = "125%";
                };
              })
            ];
          }).config;
          externalPostgresCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.externalServices = {
                  redisUrl = "redis://redis.example.internal:6379/1";
                  postgresHost = "postgres.example.internal";
                  postgresPort = 5432;
                };
                roles.endoreg-client.lxAnnotate.runtime.celeryBroker.secureTransportConfirmed = true;
              })
            ];
          }).config;
          redissBrokerCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.externalServices.redisUrl =
                  "rediss://redis.example.internal:6379/1";
              })
            ];
          }).config;
          removedRoleOptionCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.frameExtractionWorker.mode = "always";
              })
            ];
          }).config;
          removedPoolOptionCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.runtime.workerPools.frameExtraction.concurrency = 1;
              })
            ];
          }).config;
          inferenceCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.inferenceWorker = {
                  mode = "manual";
                  cudaVisibleDevices = "1";
                };
                roles.endoreg-client.lxAnnotate.runtime.workerPools.inference = {
                  concurrency = 1;
                  maxTasksPerChild = 1;
                  memoryHigh = "10G";
                  memoryMax = "14G";
                  cpuQuota = "200%";
                  nice = 7;
                  oomScoreAdjust = 300;
                };
              })
            ];
          }).config;
          streamableEnabled = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.streamableMigration.enable = true;
              })
            ];
          }).config;
          emergencyEnabled = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.storageRelief.enable = true;
                services.luxnix.lxAnnotateLocal.storageRelief.expectedFsUuid = "test-relief-fs-uuid";
              })
            ];
          }).config;
          hubTransferCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.enable = true;
                services.luxnix.lxAnnotateLocal.hub.backup.enable = true;
                services.luxnix.lxAnnotateLocal.hub.transferApi.enable = true;
                services.luxnix.lxAnnotateLocal.hub.transferApi.requireSecureTransport = true;
                services.luxnix.lxAnnotateLocal.hub.transferApi.requireMtls = true;
                services.luxnix.lxAnnotateLocal.hub.transferApi.clientCaFile = "/tmp/client-ca.pem";
                services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles = [ "/tmp/hub-recipient.pem" ];
                services.luxnix.lxAnnotateLocal.hub.transferApi.mtlsMetaKey = "X-Client-Cert-Subject";
                services.luxnix.lxAnnotateLocal.hub.transferApi.mtlsMetaValue = "$ssl_client_s_dn";
                services.luxnix.lxAnnotateLocal.runtime.deploymentRole = lib.mkForce "central_hub";
                services.luxnix.lxAnnotateLocal.django.extraSettings.IS_CENTRAL_NODE = lib.mkForce true;
              })
            ];
          }).config;
          hubHostName = hubTransferCfg.services.luxnix.lxAnnotateLocal.django.hostname;
          hubOutboundCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.outboundTransfer = {
                  enable = true;
                  clientCertificateFile = "/tmp/hub-client.crt";
                  clientKeyFile = "/tmp/hub-client.key";
                  sourceNodeSecretFile = "/tmp/hub-node-secret";
                };
                services.luxnix.lxAnnotateLocal.runtime.activationAcceptance = {
                  enable = true;
                };
              })
            ];
          }).config;
          defaultCenterCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.defaultCenterKey = "university_hospital_wuerzburg";
              })
            ];
          }).config;
          clusteredSharedCfg = (gc02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.database = {
                  ownership = "external";
                  host = "postgres.lx-annotate.svc.cluster.local";
                };
                services.luxnix.lxAnnotateLocal.runtime = {
                  autoGenerateMasterKey = false;
                  clustered = {
                    enable = true;
                    sharedStorage = true;
                    sharedMasterKeyFile = "/run/secrets/lx-annotate/master-key";
                  };
                  externalServices = {
                    redisUrl = "rediss://redis.lx-annotate.svc.cluster.local:6379/1";
                  };
                };
              })
            ];
          }).config;
        in {
          runtimeLimits = {
            roleLimits = runtimeLimitsCfg.roles.endoreg-client.lxAnnotate.runtime.limits;
            serviceLimits = runtimeLimitsCfg.services.luxnix.lxAnnotateLocal.runtime.limits;
            systemdLimits = {
              inherit (runtimeLimitsCfg.systemd.services.lx-annotate.serviceConfig) MemoryHigh MemoryMax CPUQuota;
            };
          };
          workerLimits = {
            roleWorkerLimits = workerLimitsCfg.roles.endoreg-client.lxAnnotate.runtime.workerLimits;
            serviceWorkerLimits = workerLimitsCfg.services.luxnix.lxAnnotateLocal.runtime.workerLimits;
            systemdWorkerLimits = {
              inherit (workerLimitsCfg.systemd.services."lx-annotate-celery-worker".serviceConfig) MemoryHigh MemoryMax CPUQuota;
            };
          };
          externalPostgres = {
            externalServices = externalPostgresCfg.services.luxnix.lxAnnotateLocal.runtime.externalServices;
            celeryBroker = externalPostgresCfg.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
            database = {
              inherit (externalPostgresCfg.services.luxnix.lxAnnotateLocal.database) host port;
            };
            redisServiceExists = builtins.hasAttr "lx-annotate" externalPostgresCfg.services.redis.servers;
            bootAfter = externalPostgresCfg.systemd.services.lx-annotate.after;
            workerAfter = externalPostgresCfg.systemd.services."lx-annotate-celery-worker".after;
          };
          redissBroker = redissBrokerCfg.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
          removedFrameExtractionOptions = {
            roleOptionEvaluates = (builtins.tryEval (builtins.deepSeq removedRoleOptionCfg.system.build.toplevel.drvPath true)).success;
            poolOptionEvaluates = (builtins.tryEval (builtins.deepSeq removedPoolOptionCfg.system.build.toplevel.drvPath true)).success;
          };
          inferenceWorker = let service = inferenceCfg.systemd.services."lx-annotate-celery-inference-worker"; in {
            roleWorker = inferenceCfg.roles.endoreg-client.lxAnnotate.runtime.inferenceWorker;
            serviceWorker = inferenceCfg.services.luxnix.lxAnnotateLocal.runtime.inferenceWorker;
            servicePool = inferenceCfg.services.luxnix.lxAnnotateLocal.runtime.workerPools.inference;
            wantedBy = service.wantedBy;
            restart = service.serviceConfig.Restart;
            serviceConfig = service.serviceConfig;
          };
          streamableService = let
            serviceExists = builtins.hasAttr "lx-annotate-storage-migration" streamableEnabled.systemd.services;
          in {
            inherit serviceExists;
            serviceConfig =
              if serviceExists then
                streamableEnabled.systemd.services."lx-annotate-storage-migration".serviceConfig
              else
                {};
          };
          streamableUnit = let
            enabledHasService = builtins.hasAttr "lx-annotate-storage-migration" streamableEnabled.systemd.services;
          in {
            defaultHasService = builtins.hasAttr "lx-annotate-storage-migration" gc02.config.systemd.services;
            inherit enabledHasService;
            enabledAfter =
              if enabledHasService then
                streamableEnabled.systemd.services."lx-annotate-storage-migration".after
              else
                [];
            enabledRequires =
              if enabledHasService then
                streamableEnabled.systemd.services."lx-annotate-storage-migration".requires
              else
                [];
            enabledWantedBy =
              if enabledHasService then
                streamableEnabled.systemd.services."lx-annotate-storage-migration".wantedBy
              else
                [];
          };
          emergencyStorageRelief = {
            serviceConfig = emergencyEnabled.systemd.services."lx-annotate-emergency-storage-relief".serviceConfig;
            after = emergencyEnabled.systemd.services."lx-annotate-emergency-storage-relief".after;
            wants = emergencyEnabled.systemd.services."lx-annotate-emergency-storage-relief".wants;
            requires = emergencyEnabled.systemd.services."lx-annotate-emergency-storage-relief".requires;
            requiresMountsFor = emergencyEnabled.systemd.services."lx-annotate-emergency-storage-relief".unitConfig.RequiresMountsFor;
            timerExists = builtins.hasAttr "lx-annotate-emergency-storage-relief" emergencyEnabled.systemd.timers;
            disabledHasService = builtins.hasAttr "lx-annotate-emergency-storage-relief" gc02.config.systemd.services;
          };
          hubTransfer = {
            hostName = hubTransferCfg.services.luxnix.lxAnnotateLocal.django.hostname;
            hubEnable = hubTransferCfg.services.luxnix.lxAnnotateLocal.hub.enable;
            hostExtraConfig = hubTransferCfg.services.nginx.virtualHosts.${hubHostName}.extraConfig;
            transferLocationExtraConfig = hubTransferCfg.services.nginx.virtualHosts.${hubHostName}.locations."/api/media/hub/transfers/".extraConfig;
            rootLocationExtraConfig = hubTransferCfg.services.nginx.virtualHosts.${hubHostName}.locations."/".extraConfig;
            tmpfiles = hubTransferCfg.systemd.tmpfiles.rules;
            isCentralNode = hubTransferCfg.services.luxnix.lxAnnotateLocal.django.extraSettings.IS_CENTRAL_NODE;
            hubBackupExecStart = hubTransferCfg.systemd.services.lx-annotate-hub-backup.serviceConfig.ExecStart;
            hubBackupAfter = hubTransferCfg.systemd.services.lx-annotate-hub-backup.after;
            hubBackupRequires = hubTransferCfg.systemd.services.lx-annotate-hub-backup.requires;
            hubBackupRecovery =
              hubTransferCfg.systemd.services.lx-annotate-hub-backup.serviceConfig.ExecStopPost;
            hubBackupBarrier = builtins.readFile (
              toString (lib.findFirst
                (p: lib.getName p == "lx-annotate-hub-backup-start-barrier") null
                hubTransferCfg.systemd.packages)
              + "/lib/systemd/system/lx-annotate.service.d/90-hub-backup.conf");
          };
          hubOutboundHealth = {
            execStart = hubOutboundCfg.systemd.services.lx-annotate-hub-export-health.serviceConfig.ExecStart;
            serviceAfter = hubOutboundCfg.systemd.services.lx-annotate-hub-export-health.after;
            timer = hubOutboundCfg.systemd.timers.lx-annotate-hub-export-health.timerConfig;
          };
          activationAcceptance = {
            optIn = gc02.config.environment.etc ? "luxnix/activation-acceptance.json";
            failureReports = builtins.fromJSON
              gc02.config.environment.etc."luxnix/activation-failure-reports.json".text;
            contract = builtins.fromJSON
              hubOutboundCfg.environment.etc."luxnix/activation-acceptance.json".text;
            footprintEtc = builtins.attrNames (builtins.fromJSON
              hubOutboundCfg.environment.etc."luxnix/activation-compatibility.json".text).etc;
            units = builtins.mapAttrs (_: unit: {
              inherit (unit) wantedBy;
              inherit (unit.serviceConfig) Type User;
              inherit (unit.serviceConfig) RuntimeDirectory RuntimeDirectoryPreserve;
              script = builtins.readFile unit.serviceConfig.ExecStart;
            }) {
              inherit (hubOutboundCfg.systemd.services)
                lx-annotate-hub-transfer-baseline lx-annotate-hub-transfer-verify;
            };
          };
          defaultCenter = {
            djangoDefaultCenterKey = defaultCenterCfg.services.luxnix.lxAnnotateLocal.django.extraSettings.DEFAULT_CENTER_KEY;
            fileWatcherEnvironment = envList defaultCenterCfg.systemd.services.lx-annotate-filewatcher.environment;
          };
          clusteredShared = {
            failures = map (a: a.message) (builtins.filter (a: !a.assertion
              && flake.inputs.nixpkgs.lib.hasInfix "clustered" a.message)
              clusteredSharedCfg.assertions);
            masterKeyFile = toString clusteredSharedCfg.services.luxnix.lxAnnotateLocal.runtime.masterKeyFile;
            database = {
              inherit (clusteredSharedCfg.services.luxnix.lxAnnotateLocal.database) host port;
            };
            redisUrl = clusteredSharedCfg.services.luxnix.lxAnnotateLocal.runtime.externalServices.redisUrl;
            celeryBroker = clusteredSharedCfg.services.luxnix.lxAnnotateLocal.runtime.celeryBroker;
            bootAfter = clusteredSharedCfg.systemd.services.lx-annotate.after;
            migrateAfter = clusteredSharedCfg.systemd.services."lx-annotate-migrate".after;
          };
        }
        """
    )


def test_gc_02_top_level_evaluates() -> None:
    drv_path = _gc_02_contract()["topLevelDrv"]

    assert drv_path.startswith("/nix/store/")
    assert drv_path.endswith(".drv")
    assert "nixos-system-gc-02" in drv_path


def test_lx_annotate_wheel_pin_version_and_exported_version_agree() -> None:
    evaluated = _gc_02_contract()
    artifact = evaluated["runtimeArtifact"]
    environment = dict(
        value.split("=", 1) for value in evaluated["bootServiceConfig"]["Environment"]
    )

    assert artifact["wheelPath"].endswith(
        f'lx_annotate-{artifact["packageVersion"]}-py3-none-any.whl'
    )
    assert environment["LX_ANNOTATE_PACKAGE_VERSION"] == artifact["packageVersion"]


def test_lx_annotate_candidate_wheel_sets_version_for_generated_services() -> None:
    evaluated = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          candidateWheel = builtins.toFile "lx_annotate-0.9.53-py3-none-any.whl" "";
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.runtime.wheelPath =
                  lib.mkForce candidateWheel;
              })
            ];
          }).config;
          units = cfg.systemd.services;
          keyCheck = units.lx-annotate-master-key-check;
          consumers = [
            "lx-annotate"
            "lx-annotate-master-key-check"
            "lx-annotate-celery-worker"
          ];
        in {
          wheelPath = toString cfg.services.luxnix.lxAnnotateLocal.runtime.wheelPath;
          packageVersion = cfg.services.luxnix.lxAnnotateLocal.runtime.packageVersion;
          packageName = cfg.services.lx-annotate.package.name;
          preparation = units.lx-annotate-wheel-runtime.serviceConfig.ExecStart;
          keyCheckRestart = map toString keyCheck.restartTriggers;
          serviceVersions = map
            (name: units.${name}.environment.LX_ANNOTATE_PACKAGE_VERSION) consumers;
        }
        """
    )

    assert evaluated["wheelPath"].endswith("lx_annotate-0.9.53-py3-none-any.whl")
    assert evaluated["packageVersion"] == "0.9.53"
    assert evaluated["packageName"] == "lx-annotate-wheel-runtime-0.9.53"
    assert evaluated["preparation"].endswith(
        "-lx-annotate-wheel-runtime-0.9.53/bin/lx-annotate-runtime-ensure"
    )
    assert evaluated["keyCheckRestart"][0].endswith(
        "-lx-annotate-wheel-runtime-0.9.53"
    )
    assert evaluated["serviceVersions"] == ["0.9.53"] * 3


def test_lx_annotate_repo_mode_derives_version_from_selected_package() -> None:
    evaluated = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = flake.nixosConfigurations.lx-test.config;
          webEnv = cfg.systemd.services.lx-annotate.environment;
        in {
          version = cfg.services.luxnix.lxAnnotateLocal.runtime.packageVersion;
          packageVersion = cfg.services.lx-annotate.package.version;
          webVersion = webEnv.LX_ANNOTATE_PACKAGE_VERSION;
        }
        """
    )

    assert evaluated["version"]
    assert evaluated["version"] == evaluated["packageVersion"]
    assert evaluated["version"] == evaluated["webVersion"]


def test_lx_annotate_wheel_mode_rejects_unversioned_wheel_filename() -> None:
    result = _nix_eval_expr_result(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.runtime.wheelPath =
                  lib.mkForce (builtins.toFile "lx_annotate.whl" "");
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        """
    )

    assert result.returncode != 0
    assert "runtime.wheelPath must have a versioned lx_annotate wheel" in result.stderr


def test_lx_annotate_rejects_version_in_extra_environment() -> None:
    result = _nix_eval_expr_result(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [{
              services.luxnix.lxAnnotateLocal.runtime.extraEnvironment
                .LX_ANNOTATE_PACKAGE_VERSION = "0.9.53";
            }];
          }).config;
        in cfg.system.build.toplevel.drvPath
        """
    )

    assert result.returncode != 0
    assert "LX_ANNOTATE_PACKAGE_VERSION is derived" in result.stderr


def test_lx_annotate_tmpfiles_rules_evaluate_with_runtime_storage_paths() -> None:
    rules = _gc_02_contract()["tmpfiles"]

    assert any(
        "/var/lib/lx-annotate/data/storage/streamable_videos " in rule for rule in rules
    )
    assert any(
        "/var/lib/lx-annotate/data/storage/streamable_videos/raw " in rule
        for rule in rules
    )
    assert any(
        "/var/lib/lx-annotate/data/storage/streamable_videos/processed " in rule
        for rule in rules
    )
    assert any(
        "/var/lib/lx-annotate/data/hub/backup/incoming " in rule for rule in rules
    )


def test_lx_annotate_boot_service_config_evaluates() -> None:
    service_config = _gc_02_contract()["bootServiceConfig"]

    assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
    assert service_config["ExecStart"].endswith("/bin/lx-annotate-web")
    assert "/var/lib/lx-annotate/data" in service_config["ReadWritePaths"]
    assert (
        "/var/endoreg-service-user/lx-annotate-wheel/.venv"
        in service_config["ReadWritePaths"]
    )
    env = dict(value.split("=", 1) for value in service_config["Environment"])
    assert "lx-annotate.local" in env["ALLOWED_HOSTS"].split(",")
    assert "lx-annotate.local" in env["ALLOWED_HOSTS"].split(",")
    assert env["LD_LIBRARY_PATH"].split(":")[0] == "/run/opengl-driver/lib"
    assert "/run/opengl-driver-32/lib" in env["LD_LIBRARY_PATH"].split(":")


def test_lx_annotate_generated_master_key_is_recoverable_runtime_contract() -> None:
    evaluated = _gc_02_contract()["keyRecovery"]
    secret = evaluated["managedSecret"]
    data_recovery = evaluated["dataRecovery"]

    assert evaluated["autoGenerateMasterKey"] is True
    assert evaluated["masterKeyFile"] == evaluated["autoGeneratedMasterKeyFilePath"]
    assert evaluated["masterKeyFile"] == "/etc/secrets/vault/lx_annotate_master_key"
    assert secret is not None
    assert secret["path"] == evaluated["masterKeyFile"]
    assert secret["owner"] == "endoreg-service-user"
    assert secret["permissions"] == "600"
    assert "Per-machine application master key" in secret["description"]
    # Boot-LUKS migration must retain the existing application encryption key.
    # The compatibility option still selects its record, never a replacement.
    assert "openssl" not in secret["generator"]
    refusal = subprocess.run(["bash", "-c", secret["generator"]],
                             capture_output=True, text=True)
    assert refusal.returncode == 1
    assert refusal.stdout == ""
    assert "restore the existing key before startup" in refusal.stderr

    assert data_recovery["enable"] is True
    assert data_recovery["serviceConfig"]["Type"] == "oneshot"
    assert data_recovery["serviceConfig"]["ExecStart"].endswith(
        "/bin/runLxAnnotateDataRecovery"
    )
    assert (
        "/var/lib/lx-annotate/data" in data_recovery["serviceConfig"]["ReadWritePaths"]
    )
    assert "lx-annotate-data-recovery.service" not in evaluated["bootRequires"]
    assert "lx-annotate-migrate.service" in data_recovery["before"]

    runtime_script = "\n".join(
        [
            SCRIPTS_NIX.read_text(encoding="utf-8"),
            SCRIPTS_ENV_NIX.read_text(encoding="utf-8"),
        ]
    )
    assert (
        'export LX_ANNOTATE_MASTER_KEY_FILE="${toString cfg.runtime.masterKeyFile}"'
        in runtime_script
    )
    assert "repair_managed_payloads" in runtime_script
    assert "write_repair_failure" in runtime_script
    assert (
        "migration_mark_eligible failed; continuing data recovery startup path."
        in runtime_script
    )
    assert "run_installed_django_command \"$migration_helper_python\" reap_upload_job_sources" in runtime_script


def test_lx_annotate_master_key_check_blocks_boot() -> None:
    evaluated = _gc_02_contract()["masterKeyCheck"]
    service_config = evaluated["serviceConfig"]

    assert service_config["Type"] == "oneshot"
    assert service_config["RemainAfterExit"] is True
    assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
    assert service_config["ExecStart"].endswith("/bin/runLocalMasterKeyCheck")
    assert "/var/lib/lx-annotate/data" in service_config["ReadWritePaths"]
    assert "lx-annotate-load-base-data.service" not in evaluated["after"]
    assert "lx-annotate-load-base-data.service" not in evaluated["requires"]
    assert "lx-annotate-migrate.service" in evaluated["requires"]
    assert "lx-annotate-migrate.service" in evaluated["after"]
    assert "lx-annotate-master-key-check.service" in evaluated["bootAfter"]
    assert "lx-annotate-master-key-check.service" in evaluated["bootRequires"]

    runtime_script = SCRIPTS_NIX.read_text(encoding="utf-8")
    assert 'pkgs.writeShellScriptBin "${masterKeyCheckScriptName}"' in runtime_script
    assert (
        'run_installed_django_command "${wheelVenvPythonPath}" verify_encrypted_storage'
        in runtime_script
    )


def test_lx_annotate_dedicated_celery_workers_follow_pool_contract() -> None:
    evaluated = _gc_02_contract()["workerOrganization"]
    services = evaluated["services"]
    pools = evaluated["workerPools"]

    expected_workers = {
        "maintenance": ("maintenance", "maintenance,default"),
        "pipeline": ("pipeline", "pipeline"),
        "inference": ("inference", "inference"),
        "training": ("model-training", "model_training"),
    }
    for worker_name, (hostname, queues) in expected_workers.items():
        service_config = services[worker_name]
        assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
        assert "/bin/lx-annotate-worker" in service_config["ExecStart"]
        assert f"--hostname={hostname}@%%h" in service_config["ExecStart"]
        assert f"--queues={queues}" in service_config["ExecStart"]
        assert "/var/lib/lx-annotate/data" in service_config["ReadWritePaths"]
        assert any(
            value.startswith("LD_LIBRARY_PATH=")
            for value in service_config["Environment"]
        )
        env = dict(value.split("=", 1) for value in service_config["Environment"])
        assert env["LD_LIBRARY_PATH"].split(":")[0] == "/run/opengl-driver/lib"

    for worker_name in ("pipeline", "inference", "training"):
        service_config = services[worker_name]
        pool = pools[worker_name]
        assert service_config["MemoryHigh"] == pool["memoryHigh"]
        assert service_config["MemoryMax"] == pool["memoryMax"]
        assert service_config["CPUQuota"] == pool["cpuQuota"]
        assert service_config["Nice"] == pool["nice"]
        assert service_config["OOMScoreAdjust"] == pool["oomScoreAdjust"]

    maintenance = services["maintenance"]
    maintenance_pool = pools["maintenance"]
    assert maintenance["MemoryHigh"] == evaluated["workerLimits"]["memoryHigh"]
    assert maintenance["MemoryMax"] == evaluated["workerLimits"]["memoryMax"]
    assert maintenance["CPUQuota"] == evaluated["workerLimits"]["cpuQuota"]
    assert maintenance["Nice"] == maintenance_pool["nice"]
    assert maintenance["OOMScoreAdjust"] == maintenance_pool["oomScoreAdjust"]
    assert evaluated["workerModes"] == {
        "inference": "always",
        "training": "manual",
    }
    assert "frameExtraction" not in pools
    assert services["inference"]["Restart"] == "on-failure"
    assert services["training"]["Restart"] == "no"


def test_endoreg_client_lx_annotate_runtime_limits_flow_to_systemd() -> None:
    evaluated = _gc_02_extended_contracts()["runtimeLimits"]

    assert evaluated["roleLimits"] == {
        "memoryHigh": "5G",
        "memoryMax": "9G",
        "cpuQuota": "650%",
    }
    assert evaluated["serviceLimits"] == evaluated["roleLimits"]
    assert evaluated["systemdLimits"] == {
        "MemoryHigh": "5G",
        "MemoryMax": "9G",
        "CPUQuota": "650%",
    }


def test_web_recovery_preserves_gates_and_resource_limits_on_incident_hosts() -> None:
    evaluated = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        in builtins.mapAttrs (_: host:
          let s = host.config.systemd.services.lx-annotate;
          in {
            inherit (s) requires;
            inherit (s.unitConfig) StartLimitIntervalSec;
            inherit (s.serviceConfig) Restart RestartSec OOMPolicy Nice
              IOSchedulingPriority OOMScoreAdjust MemoryMax CPUQuota;
          }
        ) { inherit (flake.nixosConfigurations) gc-02 gc-10 gs-02; }
        """
    )
    for service in evaluated.values():
        assert service["Restart"] == "always"
        assert service["RestartSec"] == 30
        assert service["StartLimitIntervalSec"] == 0
        assert service["OOMPolicy"] == "stop"
        assert service["Nice"] == service["OOMScoreAdjust"] == 0
        assert service["IOSchedulingPriority"] == 4
        assert service["MemoryMax"] != "infinity"
        assert service["CPUQuota"]
        assert "lx-annotate-master-key-check.service" in service["requires"]
        assert "lx-annotate-preflight.service" not in service["requires"]


def test_endoreg_client_lx_annotate_worker_limits_flow_to_celery_systemd() -> None:
    evaluated = _gc_02_extended_contracts()["workerLimits"]

    assert evaluated["roleWorkerLimits"] == {
        "memoryHigh": "2G",
        "memoryMax": "4G",
        "cpuQuota": "125%",
    }
    assert evaluated["serviceWorkerLimits"] == evaluated["roleWorkerLimits"]
    assert evaluated["systemdWorkerLimits"] == {
        "MemoryHigh": "2G",
        "MemoryMax": "4G",
        "CPUQuota": "125%",
    }


def test_external_postgres_endpoint_flows_to_lx_annotate_database_config() -> None:
    evaluated = _gc_02_extended_contracts()["externalPostgres"]

    assert (
        evaluated["externalServices"]["redisUrl"]
        == "redis://redis.example.internal:6379/1"
    )
    assert evaluated["celeryBroker"]["requireSecureTransport"] is True
    assert evaluated["celeryBroker"]["secureTransportConfirmed"] is True
    assert evaluated["database"] == {"host": "postgres.example.internal", "port": 5432}
    assert evaluated["redisServiceExists"] is False
    assert "postgres-endoreg-setup.service" not in evaluated["bootAfter"]
    assert "redis-lx-annotate.service" not in evaluated["bootAfter"]
    assert "redis-lx-annotate.service" not in evaluated["workerAfter"]


def test_external_plaintext_celery_broker_requires_confirmation() -> None:
    result = _nix_eval_expr_result(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.externalServices.redisUrl =
                  "redis://redis.example.internal:6379/1";
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        """
    )

    assert result.returncode != 0
    assert "runtime.celeryBroker.requireSecureTransport" in result.stderr
    assert "runtime.celeryBroker.secureTransportConfirmed" in result.stderr


def test_external_rediss_celery_broker_satisfies_secure_transport() -> None:
    evaluated = _gc_02_extended_contracts()["redissBroker"]

    assert evaluated["requireSecureTransport"] is True
    assert evaluated["secureTransportConfirmed"] is False


def test_gpu_training_worker_is_manual_and_uses_shared_database() -> None:
    evaluated = _live_host_contract()["gs01Training"]

    assert evaluated["redisUrl"] is None
    assert evaluated["database"]["host"] == "172.16.255.22"
    assert evaluated["trainingWorker"]["mode"] == "manual"
    assert evaluated["trainingWorker"]["cudaVisibleDevices"] == "0"
    assert evaluated["wantedBy"] == []
    assert evaluated["restart"] == "no"
    assert "/bin/lx-annotate-worker" in evaluated["execStart"]
    assert "--queues=model_training" in evaluated["execStart"]
    assert "/mnt/fast-nvme-cache/endoreg-training" in evaluated["readWritePaths"]
    assert any(
        "/mnt/fast-nvme-cache/endoreg-training " in rule
        for rule in evaluated["tmpfiles"]
    )


def test_gpu_server_uses_host_local_in_memory_broker() -> None:
    evaluated = _live_host_contract()["gs01Broker"]

    assert evaluated["redisUrl"] is None
    assert evaluated["redis"]["enable"] is True
    assert evaluated["redis"]["bind"] == "127.0.0.1"
    assert evaluated["redis"]["openFirewall"] is False
    assert evaluated["redis"]["appendOnly"] is False
    assert evaluated["redis"]["save"] == []
    assert evaluated["redis"]["dir"] == "/run/redis-lx-annotate"
    assert evaluated["celeryBroker"]["requireSecureTransport"] is False
    assert evaluated["celeryBroker"]["secureTransportConfirmed"] is True


def test_local_redis_broker_is_enabled_when_external_redis_is_unset() -> None:
    evaluated = _gc_02_contract()["localRedis"]

    assert evaluated["redis"]["enable"] is True
    assert evaluated["redis"]["port"] == 6379
    assert evaluated["redis"]["bind"] == "127.0.0.1"
    assert evaluated["redis"]["openFirewall"] is False
    assert evaluated["redis"]["appendOnly"] is True
    assert evaluated["redis"]["appendFsync"] == "everysec"
    assert "redis-lx-annotate.service" in evaluated["bootAfter"]
    assert "redis-lx-annotate.service" in evaluated["bootWants"]
    assert "redis-lx-annotate.service" in evaluated["workerAfter"]
    assert "redis-lx-annotate.service" in evaluated["workerWants"]
    assert "redis-lx-annotate.service" not in evaluated["workerRequires"]
    assert "lx-annotate-master-key-check.service" in evaluated["workerRequires"]
    assert "redis-lx-annotate.service" in evaluated["fileWatcherAfter"]
    assert "redis-lx-annotate.service" not in evaluated["fileWatcherRequires"]
    assert evaluated["celeryBroker"]["requireSecureTransport"] is False
    assert evaluated["celeryBroker"]["secureTransportConfirmed"] is False


def test_wheel_migrations_gate_web_and_catalogue_loading_is_manual() -> None:
    evaluated = _gc_02_contract()["wheelBootstrap"]

    assert evaluated["migrate"]["Type"] == "oneshot"
    assert evaluated["migrate"]["ExecStart"].endswith(
        "lx-annotate-migrate-with-legacy-history-fallback"
    )
    assert evaluated["loadBaseData"]["Type"] == "oneshot"
    assert (
        "lx-annotate-load-base-data-service" in evaluated["loadBaseData"]["ExecStart"]
    )
    assert "lx-annotate-load-base-data.service" not in evaluated["bootAfter"]
    assert "lx-annotate-load-base-data.service" not in evaluated["bootRequires"]
    assert "lx-annotate-data-recovery.service" not in evaluated["bootRequires"]


def test_lx_annotate_wheel_celery_worker_exports_shared_runtime_env() -> None:
    for name in ("default", "pipeline", "inference", "training"):
        service = _gc_02_contract()["celeryServices"][name]
        environment = dict(value.split("=", 1) for value in service["Environment"])
        assert environment["LX_RUNTIME_ROOT"] == "/var/lib/lx-annotate/data"
        assert environment["DJANGO_DB_HOST"] == "localhost"
        assert environment["LX_ANNOTATE_MASTER_KEY_FILE"].startswith("/")
        assert "LX_ANNOTATE_MASTER_KEY" not in environment
        assert service["EnvironmentFile"] == "/var/lib/lx-annotate/.env.systemd"


def test_lx_annotate_celery_worker_service_config_evaluates() -> None:
    services = _gc_02_contract()["celeryServices"]
    service_config = services["default"]
    pipeline_config = services["pipeline"]
    inference_config = services["inference"]

    assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
    assert "/bin/lx-annotate-worker" in service_config["ExecStart"]
    assert "--queues=maintenance,default" in service_config["ExecStart"]
    assert (
        "lx-annotate-master-key-check.service"
        in _gc_02_contract()["localRedis"]["workerRequires"]
    )
    assert (
        "lx-annotate-load-base-data.service"
        not in _gc_02_contract()["localRedis"]["workerAfter"]
    )
    assert "--queues=pipeline" in pipeline_config["ExecStart"]
    assert "--queues=inference" in inference_config["ExecStart"]
    assert pipeline_config["CPUQuota"] == "45%"
    assert inference_config["CPUQuota"] == "250%"
    assert inference_config["MemoryHigh"] == "12G"
    assert inference_config["MemoryMax"] == "16G"
    assert inference_config["Nice"] == 10
    assert inference_config["Restart"] == "on-failure"
    assert (
        "/var/endoreg-service-user/lx-annotate-wheel"
        in service_config["ReadWritePaths"]
    )
    assert (
        "/var/endoreg-service-user/lx-annotate-wheel/.venv"
        in service_config["ReadWritePaths"]
    )
    assert "/var/lib/lx-annotate/data" in service_config["ReadWritePaths"]


def test_lx_annotate_ffmpeg_worker_allows_warm_task_shutdown() -> None:
    service_config = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = flake.nixosConfigurations.gc-02.config;
        in
          cfg.systemd.services."lx-annotate-celery-ffmpeg-worker".serviceConfig
        """
    )

    assert "--queues=ffmpeg_media" in service_config["ExecStart"]
    assert service_config["TimeoutStopSec"] == "6h15min"


def test_lx_annotate_celery_visibility_timeout_reaches_gc_05_consumers() -> None:
    evaluated = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          base = flake.nixosConfigurations.gc-05;
          cfg = (base.extendModules {
            modules = [
              ({ ... }: {
                roles.endoreg-client.lxAnnotate.runtime.celeryBroker.visibilityTimeoutSeconds =
                  lib.mkForce 93600;
              })
            ];
          }).config;
        in {
          defaultServiceValue = base.config.services.luxnix.lxAnnotateLocal.runtime.celeryBroker.visibilityTimeoutSeconds;
          roleValue = cfg.roles.endoreg-client.lxAnnotate.runtime.celeryBroker.visibilityTimeoutSeconds;
          serviceValue = cfg.services.luxnix.lxAnnotateLocal.runtime.celeryBroker.visibilityTimeoutSeconds;
          web = cfg.systemd.services.lx-annotate.environment.CELERY_VISIBILITY_TIMEOUT_SECONDS;
          pipeline = cfg.systemd.services."lx-annotate-celery-pipeline-worker".environment.CELERY_VISIBILITY_TIMEOUT_SECONDS;
          ffmpeg = cfg.systemd.services."lx-annotate-celery-ffmpeg-worker".environment.CELERY_VISIBILITY_TIMEOUT_SECONDS;
        }
        """
    )

    assert evaluated == {
        "defaultServiceValue": 90000,
        "roleValue": 93600,
        "serviceValue": 93600,
        "web": "93600",
        "pipeline": "93600",
        "ffmpeg": "93600",
    }


def test_lx_annotate_rejects_visibility_timeout_without_safety_margin() -> None:
    result = _nix_eval_expr_result(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gc-05.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.runtime.celeryBroker.visibilityTimeoutSeconds =
                  lib.mkForce 86400;
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        """
    )

    assert result.returncode != 0
    assert "must be at least one hour longer" in result.stderr


def test_lx_annotate_hls_backfill_defers_during_active_imports() -> None:
    exec_condition = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = flake.nixosConfigurations.gc-05.config;
        in
          cfg.systemd.services."lx-annotate-hls-backfill".serviceConfig.ExecCondition
        """
    )

    assert "\n" not in exec_condition
    assert exec_condition.endswith("-lx-annotate-hls-backfill-allowed")

    module_source = (
        REPO_ROOT
        / "modules/nixos/services/lx-annotate-local/subservices"
        / "lx-annotate-hls-backfill.nix"
    ).read_text(encoding="utf-8")
    assert "UploadJob.objects.filter" in module_source
    for status in ("pending", "processing", "retrying"):
        assert status in module_source
def test_lx_annotate_frame_extraction_worker_is_removed() -> None:
    evaluated = _gc_02_contract()["frameExtractionWorkerRemoved"]

    # Frame files are export-only; exports never use a Celery queue.
    assert evaluated == {
        "serviceExists": False,
        "timerExists": False,
        "queueEnv": False,
    }


def test_removed_frame_extraction_options_fail_evaluation() -> None:
    evaluated = _gc_02_extended_contracts()["removedFrameExtractionOptions"]

    assert evaluated == {
        "roleOptionEvaluates": False,
        "poolOptionEvaluates": False,
    }


def test_endoreg_client_inference_worker_options_flow_to_service() -> None:
    evaluated = _gc_02_extended_contracts()["inferenceWorker"]

    assert evaluated["serviceWorker"] == evaluated["roleWorker"]
    assert evaluated["serviceWorker"]["mode"] == "manual"
    assert evaluated["serviceWorker"]["cudaVisibleDevices"] == "1"
    assert evaluated["servicePool"]["memoryHigh"] == "10G"
    assert evaluated["wantedBy"] == []
    assert evaluated["restart"] == "no"
    assert evaluated["serviceConfig"]["MemoryHigh"] == "10G"
    assert evaluated["serviceConfig"]["MemoryMax"] == "14G"
    assert evaluated["serviceConfig"]["CPUQuota"] == "200%"


def test_lx_annotate_filewatcher_service_config_uses_wheel_runtime_paths() -> None:
    service_config = _gc_02_contract()["fileWatcherServiceConfig"]

    assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
    assert service_config["ExecStart"].endswith("/bin/lx-annotate-watch --once")
    assert (
        "/var/endoreg-service-user/lx-annotate-wheel"
        in service_config["ReadWritePaths"]
    )
    assert (
        "/var/endoreg-service-user/lx-annotate-wheel/.venv"
        in service_config["ReadWritePaths"]
    )
    assert "/var/lib/lx-annotate/data" in service_config["ReadWritePaths"]


def test_lx_annotate_intake_contract_has_one_configurable_root() -> None:
    assert _gc_02_contract()["intakeDirs"] == {
        "importRoot": "data/import",
    }


def test_lx_annotate_local_exposes_generic_runtime_env_override() -> None:
    values = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [{
              services.luxnix.lxAnnotateLocal.runtime.extraEnvironment.TEST_CUSTOM_ENV =
                "configured";
            }];
          }).config;
        in builtins.map
          (name: cfg.systemd.services.${name}.environment.TEST_CUSTOM_ENV)
          [ "lx-annotate" "lx-annotate-filewatcher"
            "lx-annotate-celery-ffmpeg-worker" ]
        """
    )

    assert values == ["configured", "configured", "configured"]


def test_lx_annotate_filewatcher_exports_only_canonical_data_root() -> None:
    environment = _gc_02_contract()["fileWatcherServiceConfig"]["Environment"]

    assert "LX_RUNTIME_ROOT=/var/lib/lx-annotate/data" in environment
    retired = {
        "DATA_DIR",
        "STORAGE_DIR",
        "LX_ANNOTATE_DATA_DIR",
        "LX_ANNOTATE_ENCRYPTED_DATA_DIR",
        "PROTECTED_MEDIA_ROOT",
        "LX_ANNOTATE_STREAMABLE_VIDEO_ROOT",
        "LX_ANNOTATE_STREAMABLE_VIDEO_RAW_ROOT",
        "LX_ANNOTATE_STREAMABLE_VIDEO_PROCESSED_ROOT",
    }
    assert not retired.intersection(value.split("=", 1)[0] for value in environment)
    assert not any(value.startswith("WATCHER_") for value in environment)


def test_custom_runtime_root_reaches_web_watcher_and_workers() -> None:
    roots = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [{
              services.luxnix.lxAnnotateLocal.runtime.encryptedDataDir =
                lib.mkForce "/srv/protected/clinical";
            }];
          }).config;
        in builtins.map
          (name: cfg.systemd.services.${name}.environment.LX_RUNTIME_ROOT)
          [ "lx-annotate" "lx-annotate-filewatcher"
            "lx-annotate-celery-ffmpeg-worker" ]
        """
    )
    assert roots == ["/srv/protected/clinical"] * 3


def test_all_hosts_export_runtime_root_to_application_services() -> None:
    hosts = _nix_eval_expr_json(
        'builtins.attrNames (builtins.getFlake "__LUXNIX_FLAKE_URI__")'
        ".nixosConfigurations"
    )
    enabled_hosts = []
    # Evaluate separately to bound memory use as the fleet grows.
    for host in hosts:
        contract = _nix_eval_expr_json(
            """
            let
              flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
              lib = flake.inputs.nixpkgs.lib;
              cfg = flake.nixosConfigurations.__HOST__.config;
              app = cfg.services.luxnix.lxAnnotateLocal;
              services = lib.filterAttrs
                (name: _: name == "lx-annotate"
                  || name == "lx-annotate-filewatcher"
                  || lib.hasPrefix "lx-annotate-celery-" name)
                cfg.systemd.services;
            in if !app.enable then null else {
              root = app.runtime.encryptedDataDir;
              services = lib.mapAttrs (_: service: {
                root = service.environment.LX_RUNTIME_ROOT or null;
                requires = service.requires;
                after = service.after;
              }) services;
              environmentScript = if "__HOST__" == "gs-02" then
                builtins.readFile
                  cfg.systemd.services.lx-annotate-runtime-env.serviceConfig.ExecStart
                else null;
            }
            """.replace("__HOST__", host)
        )
        if contract is None:
            continue
        enabled_hosts.append(host)
        root = contract["root"]
        assert root.startswith("/"), host
        assert contract["services"], host
        for name, service in contract["services"].items():
            assert service["root"] == root, (host, name)
            assert "lx-annotate-runtime-env.service" in service["requires"], (
                host, name
            )
            assert "lx-annotate-runtime-env.service" in service["after"], (host, name)
        if host == "gs-02":
            assert "lx-annotate-celery-beat" in contract["services"]
            # EnvironmentFile takes precedence over systemd's Environment entries.
            assert f'LX_RUNTIME_ROOT="{root}"' in contract["environmentScript"]
    assert "gs-02" in enabled_hosts


def test_lx_annotate_filewatcher_path_triggers_on_runtime_intake_drops() -> None:
    path_unit = _gc_02_contract()["fileWatcherPath"]
    path_config = path_unit["pathConfig"]

    assert "multi-user.target" in path_unit["wantedBy"]
    assert path_config["Unit"] == "lx-annotate-filewatcher.service"
    assert path_config["MakeDirectory"] is True
    assert path_config["PathChanged"] == [
        "/var/lib/lx-annotate/data/import/video_import",
        "/var/lib/lx-annotate/data/import/report_import",
        "/var/lib/lx-annotate/data/import/preanonymized_import",
    ]


def test_lx_annotate_acceptance_service_config_evaluates() -> None:
    service_config = _gc_02_contract()["acceptanceServiceConfig"]

    assert service_config["Type"] == "oneshot"
    assert service_config["WorkingDirectory"] == "/var/lib/lx-annotate/data"
    assert "lx-annotate-acceptance" in service_config["ExecStart"]
    assert service_config["EnvironmentFile"] == "/var/lib/lx-annotate/.env.systemd"


def test_lx_annotate_tls_uses_public_hostname_and_strict_acceptance() -> None:
    tls = _gc_02_tls_contract()

    assert tls["hostname"] == "lx-annotate.local"
    assert tls["baseUrl"] == "https://lx-annotate.local"
    assert tls["httpProtocol"] == "https"
    assert tls["useHttps"] is True
    assert "lx-annotate.local" in tls["nginxVirtualHosts"]
    assert "wg-lux-mcp.local" in tls["nginxVirtualHosts"]
    assert tls["publicCertPath"] == ("/run/lx-annotate-ssl/lx-annotate-selfsigned.crt")
    assert '-subj "/CN=lx-annotate.local"' in tls["generatorScript"]
    assert "subjectAltName=DNS:lx-annotate.local" in tls["generatorScript"]
    assert "DNS:wg-lux-mcp.local" in tls["generatorScript"]
    assert tls["mcpVhost"] == {
        "forceSSL": True,
        "certificate": "/var/lib/lx-annotate-ssl/lx-annotate-selfsigned.crt",
        "proxyPass": "http://127.0.0.1:8765",
    }
    assert "--cacert" in tls["acceptanceScript"]
    assert "--insecure" not in tls["acceptanceScript"]
    assert (
        "https://lx-annotate.local/static/.vite/manifest.json"
        in (tls["acceptanceScript"])
    )


def test_all_lx_annotate_acceptance_scripts_verify_tls() -> None:
    source = SCRIPTS_NIX.read_text(encoding="utf-8")
    service_source = _service_source()

    assert "import ../scripts/acceptance-static.nix" in service_source
    helper = (SCRIPTS_NIX.parent / "scripts/acceptance-static.nix").read_text()
    assert "--cacert" in helper
    assert "--insecure" not in helper
    assert "--insecure" not in source
    assert "--insecure" not in service_source


def test_lx_annotate_streamable_migration_service_config_evaluates() -> None:
    evaluated = _gc_02_extended_contracts()["streamableService"]

    assert evaluated["serviceExists"] is True
    assert evaluated["serviceConfig"]["Type"] == "oneshot"
    assert evaluated["serviceConfig"]["ExecStart"].endswith(
        "/bin/lx-annotate-migrate-video-streamable-storage --apply"
    )


def test_lx_annotate_streamable_migration_unit_is_opt_in_manual() -> None:
    evaluated = _gc_02_extended_contracts()["streamableUnit"]

    assert evaluated["defaultHasService"] is True
    assert evaluated["enabledHasService"] is True
    assert "lx-annotate-runtime-env.service" in evaluated["enabledAfter"]
    assert "lx-annotate-load-base-data.service" not in evaluated["enabledRequires"]
    assert "lx-annotate-master-key-check.service" in evaluated["enabledRequires"]
    assert evaluated["enabledWantedBy"] == []


def test_emergency_storage_relief_service_is_opt_in_and_mount_gated() -> None:
    enabled = _gc_02_extended_contracts()["emergencyStorageRelief"]
    disabled_has_service = enabled["disabledHasService"]

    assert disabled_has_service is False
    assert enabled["serviceConfig"]["Type"] == "oneshot"
    assert enabled["serviceConfig"]["ExecStart"].endswith(
        "/bin/runLxAnnotateEmergencyStorageRelief"
    )
    assert enabled["serviceConfig"]["ProtectSystem"] == "full"
    assert "/mnt/endoreg-client-storage" in enabled["requiresMountsFor"]
    assert enabled["timerExists"] is False


def test_emergency_storage_relief_helper_uses_verified_archive_contract() -> None:
    source = "\n".join(
        [
            CONFIG_NIX.read_text(encoding="utf-8"),
            STORAGE_RELIEF_NIX.read_text(encoding="utf-8"),
            Path(
                "/home/admin/endoreg-db/endoreg_db/management/commands/emergency_storage_relief.py"
            ).read_text(encoding="utf-8"),
        ]
    )

    assert "emergency_storage_relief --config" in source
    assert "builtins.readFile ./storage-relief.py" not in source
    assert 'mountpoint" -q "$external_mount_point"' in source
    assert 'findmnt" -n -o SOURCE --target "$external_mount_point"' in source
    assert "expectedDeviceId or expectedFsUuid" in source
    assert "atomic_copy_file" in source
    assert "atomic_move_file" in source
    assert "safe_unlink_file" in source
    assert "get_file_hash" in source
    assert "staging_destination" in source
    assert "ReliefResourceKind" in source
    options_source = _option_source()
    assert "validatedExportMarkerNames" in source
    assert ".lx-annotate-export-validated.json" in options_source
    assert "lx_annotate_storage_relief_complete" in source


def test_hub_transfer_api_extend_modules_enables_nginx_and_backup_surfaces() -> None:
    evaluated = _gc_02_extended_contracts()["hubTransfer"]

    assert evaluated["hubEnable"] is True
    assert "ssl_verify_client optional;" in evaluated["hostExtraConfig"]
    assert "ssl_client_certificate /tmp/client-ca.pem;" in evaluated["hostExtraConfig"]
    assert (
        "if ($ssl_client_verify != SUCCESS)" in evaluated["transferLocationExtraConfig"]
    )
    assert "return 403;" in evaluated["transferLocationExtraConfig"]
    standard_proxy_headers = (
        "proxy_set_header Host ",
        "proxy_set_header X-Forwarded-Host ",
        "proxy_set_header X-Forwarded-Proto ",
        "proxy_set_header X-Forwarded-For ",
        "proxy_set_header X-Real-IP ",
    )
    assert not any(
        header in evaluated["transferLocationExtraConfig"]
        for header in standard_proxy_headers
    )
    assert (
        "proxy_set_header X-Client-Cert-Verified $ssl_client_verify;"
        in evaluated["transferLocationExtraConfig"]
    )
    assert (
        "proxy_set_header X-Client-Cert-Verified $ssl_client_verify;"
        in evaluated["rootLocationExtraConfig"]
    )
    assert any(
        "/var/lib/lx-annotate/data/hub " in rule for rule in evaluated["tmpfiles"]
    )
    assert any(
        "/var/lib/lx-annotate/data/hub/backup/incoming " in rule
        for rule in evaluated["tmpfiles"]
    )
    assert any(
        "/var/lib/lx-annotate/data/hub/backup/snapshots " in rule
        for rule in evaluated["tmpfiles"]
    )
    assert any(
        "/var/lib/lx-annotate/data/hub/backup/manifests " in rule
        for rule in evaluated["tmpfiles"]
    )
    assert evaluated["hubBackupExecStart"].endswith("/bin/luxnix-hub-backup capture")
    assert "postgresql.service" in evaluated["hubBackupAfter"]
    assert "postgresql.service" in evaluated["hubBackupRequires"]
    assert evaluated["hubBackupRecovery"].endswith("/bin/luxnix-hub-backup recover")
    assert ("ConditionPathExists=!/run/luxnix-hub-backup/quiescing"
            in evaluated["hubBackupBarrier"])


def test_hub_outbound_maintenance_respects_foreground_request_throttle() -> None:
    result = _nix_eval_expr_json("""
      let
        flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        lib = flake.inputs.nixpkgs.lib;
        inspect = enabled:
          let
            host = flake.nixosConfigurations.gc-10.extendModules {
              modules = [{
                services.luxnix.lxAnnotateLocal.runtime.frontendRequestThrottle.enable =
                  lib.mkForce enabled;
              }];
            };
            units = host.config.systemd.services;
          in {
            health = units.lx-annotate-hub-export-health.serviceConfig.Slice or null;
            recovery = units.lx-annotate-hub-export-recovery.serviceConfig.Slice or null;
          };
      in { enabled = inspect true; disabled = inspect false; }
    """)
    assert result == {
        "enabled": {
            "health": "lx-annotate-background.slice",
            "recovery": "lx-annotate-background.slice",
        },
        "disabled": {"health": None, "recovery": None},
    }


def test_hub_outbound_health_timer_classifies_and_alerts_on_transfer_failures() -> None:
    evaluated = _gc_02_extended_contracts()["hubOutboundHealth"]

    assert evaluated["execStart"].endswith(
        "/bin/lx-annotate-manage check_hub_export_health"
    )
    assert "lx-annotate-celery-hub-transfer-worker.service" in evaluated["serviceAfter"]
    assert evaluated["timer"]["Persistent"] is True
    assert evaluated["timer"]["Unit"] == "lx-annotate-hub-export-health.service"


def test_activation_acceptance_contract_includes_hub_transfer_invariant() -> None:
    evaluated = _gc_02_extended_contracts()["activationAcceptance"]

    # Fleet hosts stay unchanged until a host opts in.
    assert evaluated["optIn"] is False
    assert evaluated["contract"] == {
        "version": 1,
        "units": ["lx-annotate-acceptance.service"],
        "invariants": [
            {
                "name": "hub-transfer",
                "before": "lx-annotate-hub-transfer-baseline.service",
                "after": "lx-annotate-hub-transfer-verify.service",
            }
        ],
        "settle_seconds": 30,
        "attempts": 3,
        "interval_seconds": 20,
    }
    # Tuning the observation policy must not demand a compatibility receipt.
    assert "luxnix/activation-acceptance.json" not in evaluated["footprintEtc"]
    assert "luxnix/activation-failure-reports.json" not in evaluated["footprintEtc"]
    assert evaluated["failureReports"] == {
        "version": 1,
        "user": "admin",
        "directory": "Desktop/LuxNix-Activation-Failures",
    }
    for name, mode in (("baseline", "capture"), ("verify", "verify")):
        unit = evaluated["units"][f"lx-annotate-hub-transfer-{name}"]
        assert unit["wantedBy"] == []
        assert unit["Type"] == "oneshot"
        assert unit["User"] != "root"
        assert unit["RuntimeDirectory"] == "lx-annotate-hub-transfer-guard"
        assert unit["RuntimeDirectoryPreserve"] is True
        assert f"[ {mode} = capture ]" in unit["script"]
        assert "check_hub_export_health --no-fail-on-attention" in unit["script"]
        # Promotion gate only: the guard never dispatches, repairs or restores.
        assert "dispatch_hub_export_recovery" not in unit["script"]
        assert "pg_restore" not in unit["script"]


def test_endoreg_client_default_center_key_flows_to_lx_annotate_runtime_env() -> None:
    evaluated = _gc_02_extended_contracts()["defaultCenter"]

    assert evaluated["djangoDefaultCenterKey"] == "university_hospital_wuerzburg"
    assert (
        "LX_ANNOTATE_DEFAULT_CENTER=university_hospital_wuerzburg"
        in evaluated["fileWatcherEnvironment"]
    )


def test_lx_annotate_deployment_role_distinguishes_central_servers_from_center_nodes() -> (
    None
):
    evaluated = _live_host_contract()["deploymentRoles"]

    assert evaluated["laptopRole"] == "site_node"
    assert "ENDOREG_DEPLOYMENT_ROLE=site_node" in evaluated["laptopEnvironment"]
    assert evaluated["serverRole"] == "central_hub"
    assert evaluated["serverHubEnable"] is True
    assert evaluated["serverRequireMtls"] is True


def test_lx_annotate_gs02_transfer_api_and_vault_live_contract() -> None:
    evaluated = _live_host_contract()["hubTransfer"]

    assert evaluated["hostName"] == "gs-02.intern"
    assert evaluated["sslCertificatePath"] == "/var/lib/luxnix-vault-pki/server.crt"
    assert evaluated["nginxCertificate"] == "/var/lib/luxnix-vault-pki/server.crt"
    assert evaluated["nginxCertificateKey"] == "/var/lib/luxnix-vault-pki/server.key"
    assert evaluated["role"] == "central_hub"
    assert evaluated["hubEnable"] is True
    assert evaluated["transferEnable"] is True
    assert evaluated["requireSecure"] is True
    assert evaluated["requireMtls"] is True
    assert evaluated["clientCaFile"] == "/var/lib/lx-annotate/hub-pki/client-ca.pem"
    assert evaluated["recipientPrivateKeyFiles"] == [
        "/etc/secrets/vault/hub-pki/hub-recipient-current.pem"
    ]
    assert evaluated["provisionedNodeKeys"] == [
        "gc-02",
        "gc-04",
        "gc-05",
        "gc-06",
        "gc-07",
        "gc-08",
        "gc-09",
        "gc-10",
        "gs-02",
    ]
    assert "ENDOREG_ENABLE_INCOMING_HUB_TRANSFERS=true" in evaluated["bootEnvironment"]
    assert "ENDOREG_HUB_TRANSFER_REQUIRE_MTLS=true" in evaluated["bootEnvironment"]
    assert (
        "ENDOREG_HUB_TRANSFER_RECIPIENT_PRIVATE_KEY_FILES=/etc/secrets/vault/hub-pki/hub-recipient-current.pem"
        in evaluated["bootEnvironment"]
    )
    assert "ssl_verify_client optional;" in evaluated["nginxExtraConfig"]
    assert (
        "ssl_client_certificate /var/lib/lx-annotate/hub-pki/client-ca.pem;"
        in evaluated["nginxExtraConfig"]
    )
    assert evaluated["vaultEnabled"] is True
    assert evaluated["vaultStorageBackend"] == "raft"
    assert evaluated["vaultAddress"] == "172.16.255.22:8200"
    assert evaluated["vaultServerCaFile"] == "/var/lib/luxnix-vault-pki/ca.crt"
    assert evaluated["vaultServerCertFile"] == "/var/lib/luxnix-vault-pki/server.crt"
    assert evaluated["vaultManagedTls"]["enable"] is True
    assert evaluated["vaultManagedTls"]["dnsNames"] == [
        "vault.endo-reg.net",
        "gs-02.intern",
    ]
    assert "luxnix-vault-maintain-server-tls" in evaluated["vaultManagedTlsExecStart"]
    assert set(evaluated["vaultManagedTlsBefore"]) >= {
        "vault.service",
        "nginx.service",
    }
    assert set(evaluated["vaultManagedTlsRequiredBy"]) >= {
        "vault.service",
        "nginx.service",
    }
    assert (
        "reload-vault-after-leaf-rotation" in evaluated["vaultManagedTlsExecStartPost"]
    )
    assert evaluated["database"]["host"] == "127.0.0.1"
    assert 8200 in evaluated["vaultFirewallPorts"]
    assert "publish-lx-hub-client-ca" in evaluated["caPublisherExecStart"]


def test_lx_annotate_gs02_large_transfer_http_and_local_redis_contract() -> None:
    evaluated = _live_host_contract()["hubTransfer"]

    assert evaluated["maxUploadBytes"] == 50 * 1024 * 1024 * 1024
    assert evaluated["httpTimeoutSeconds"] == 12 * 60 * 60
    transfer_nginx = evaluated["transferLocationExtraConfig"]
    assert "proxy_http_version 1.1;" in transfer_nginx
    assert "client_max_body_size 53687091200;" in transfer_nginx
    assert "client_body_timeout 43200s;" in transfer_nginx
    assert "proxy_request_buffering off;" in transfer_nginx
    assert "proxy_buffering off;" in transfer_nginx
    assert "proxy_read_timeout 43200s;" in transfer_nginx
    assert "proxy_send_timeout 43200s;" in transfer_nginx
    assert evaluated["redis"]["enable"] is True
    assert evaluated["redis"]["port"] == 6379
    assert evaluated["redis"]["bind"] == "127.0.0.1"
    assert evaluated["redis"]["openFirewall"] is False
    assert evaluated["redis"]["appendOnly"] is False
    assert evaluated["redis"]["save"] == []
    assert evaluated["redis"]["settings"]["dir"] == "/run/redis-lx-annotate"
    assert evaluated["celeryBrokerUrl"] == "redis://localhost:6379/1"
    assert evaluated["celeryBroker"]["requireSecureTransport"] is False
    assert evaluated["celeryBroker"]["secureTransportConfirmed"] is True


def test_lx_annotate_gc02_outbound_transfer_is_vault_backed_and_fail_closed() -> None:
    evaluated = _live_host_contract()["siteTransfer"]

    assert evaluated["outbound"]["enable"] is True
    assert evaluated["outbound"]["requireMtls"] is True
    assert evaluated["outbound"]["requestTimeoutSeconds"] == 12 * 60 * 60
    assert evaluated["outbound"]["staleAfterSeconds"] == 15 * 60 * 60
    assert (
        evaluated["outbound"]["caFile"]
        == "/etc/secrets/vault/hub-pki/vault-server-ca.pem"
    )
    assert (
        evaluated["outbound"]["sourceNodeSecretFile"]
        == "/etc/secrets/vault/hub-pki/source-node-secret"
    )
    assert (
        evaluated["outbound"]["recipientPublicKeyFile"]
        == "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
    )
    assert evaluated["vaultClient"]["auth"]["method"] == "approle"
    assert evaluated["vaultClient"]["hubPki"]["enable"] is True
    assert evaluated["nodeProvisioning"]["enable"] is True
    assert (
        "luxnix-vault-issue-hub-client-certificate.service"
        in evaluated["workerRequires"]
    )
    assert "lx-annotate-hub-node-provisioning.service" in evaluated["workerRequires"]
    assert "lx-annotate-hub-envelope-key-preflight.service" in evaluated["workerRequires"]
    assert (
        "LX_ANNOTATE_HUB_EXPORT_RECIPIENT_PUBLIC_KEY_FILE=/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
        in evaluated["workerEnvironment"]
    )
    assert (
        "LX_ANNOTATE_HUB_EXPORT_REQUEST_TIMEOUT_SECONDS=43200"
        in evaluated["workerEnvironment"]
    )
    assert (
        "LX_ANNOTATE_HUB_EXPORT_STALE_AFTER_SECONDS=54000"
        in evaluated["workerEnvironment"]
    )
    assert "gs-02.intern" in evaluated["hubVpnAliases"]
    assert "vault.endo-reg.net" in evaluated["hubVpnAliases"]
    assert (
        evaluated["certificateIssuerEnvironmentFile"] == "-/run/luxnix/vault/vault.env"
    )


def test_all_active_gc_hosts_are_ready_for_fail_closed_hub_transfer() -> None:
    evaluated = _live_host_contract()["siteTransfers"]
    expected_hosts = {
        "gc-02",
        "gc-04",
        "gc-05",
        "gc-06",
        "gc-07",
        "gc-08",
        "gc-09",
        "gc-10",
    }

    assert set(evaluated) == expected_hosts
    for host_name, contract in evaluated.items():
        assert contract["evaluatedHostName"] == host_name
        assert contract["role"] == "site_node"
        assert contract["runtimeMode"] == "wheel"
        assert contract["outbound"]["enable"] is True
        assert contract["outbound"]["requireMtls"] is True
        assert contract["outbound"]["requestTimeoutSeconds"] == 12 * 60 * 60
        assert contract["outbound"]["staleAfterSeconds"] == 15 * 60 * 60
        assert contract["outbound"]["caFile"] == (
            "/etc/secrets/vault/hub-pki/vault-server-ca.pem"
        )
        assert contract["outbound"]["recipientPublicKeyFile"] == (
            "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
        )
        assert (
            "LX_ANNOTATE_HUB_EXPORT_RECIPIENT_PUBLIC_KEY_FILE=/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
            in contract["workerEnvironment"]
        )
        assert (
            "LX_ANNOTATE_HUB_EXPORT_REQUEST_TIMEOUT_SECONDS=43200"
            in contract["workerEnvironment"]
        )
        assert contract["nodeKeys"] == [host_name, "gs-02"]
        assert contract["hubPkiEnable"] is True
        assert contract["hubPkiCommonName"] == f"{host_name}.intern"
        assert contract["vaultAddress"] == "https://vault.endo-reg.net:8200"
        assert contract["vaultAuthMethod"] == "approle"
        assert "vault.endo-reg.net" in contract["vaultVpnAliases"]
        assert (
            "d /etc/secrets/vault/hub-pki 0750 root sensitiveServices - -"
            in contract["tmpfiles"]
        )


def test_lx_annotate_transfer_endpoints_reject_disabled_mtls() -> None:
    for host, option_path in (
        ("gc-02", "hub.outboundTransfer.requireMtls"),
        ("gs-02", "hub.transferApi.requireMtls"),
    ):
        result = _nix_eval_expr_result(
            f'''
            let
              flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
              lib = flake.inputs.nixpkgs.lib;
              cfg = (flake.nixosConfigurations.{host}.extendModules {{
                modules = [
                  ({{ ... }}: {{
                    services.luxnix.lxAnnotateLocal.{option_path} = lib.mkForce false;
                  }})
                ];
              }}).config;
            in cfg.system.build.toplevel.drvPath
            '''
        )

        assert result.returncode != 0
        assert f"{option_path} = true" in result.stderr


def test_transfer_security_cannot_be_overridden_in_extra_environment() -> None:
    result = _nix_eval_expr_json("""
      let
        flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        lib = flake.inputs.nixpkgs.lib;
        accepted = host: key: let
          cfg = (flake.nixosConfigurations.${host}.extendModules {
            modules = [ { services.luxnix.lxAnnotateLocal.runtime.extraEnvironment.${key} = "0"; } ];
          }).config;
        in !(lib.any (a: !a.assertion && lib.hasPrefix "Configure transfer identities" a.message)
          cfg.assertions);
      in [
        (accepted "gc-09" "LX_ANNOTATE_HUB_EXPORT_REQUIRE_MTLS")
        (accepted "gc-09" "LX_ANNOTATE_HUB_EXPORT_RECIPIENT_PUBLIC_KEY_FILE")
        (accepted "gs-02" "ENDOREG_HUB_TRANSFER_MTLS_META_KEY")
        (accepted "gs-02" "ENDOREG_HUB_TRANSFER_RECIPIENT_PRIVATE_KEY_FILES")
        (accepted "gc-09" "TEST_CUSTOM_ENV")
      ]
    """)
    assert result == [False, False, False, False, True]


def test_lx_annotate_rejects_partial_external_tls_identity() -> None:
    result = _nix_eval_expr_result(
        '''
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gs-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.django.sslKeyPath = lib.mkForce null;
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        '''
    )

    assert result.returncode != 0
    assert "sslCertificatePath and sslKeyPath must either both be set" in result.stderr


def test_lx_annotate_hub_transfer_rejects_missing_private_recipient_identity() -> None:
    result = _nix_eval_expr_result(
        '''
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gs-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles = lib.mkForce [ ];
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        '''
    )

    assert result.returncode != 0
    assert "one current and at most two distinct retiring" in result.stderr


def test_lx_annotate_hub_transfer_exports_current_and_retiring_recipient_identities() -> None:
    evaluated = _nix_eval_expr_json(
        '''
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gs-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles = lib.mkForce [
                  "/run/secrets/hub-recipient-current.pem"
                  "/run/secrets/hub-recipient-retiring.pem"
                ];
              })
            ];
          }).config;
        in {
          privateKeyFiles = cfg.services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles;
          environmentValue = cfg.systemd.services.lx-annotate.environment.ENDOREG_HUB_TRANSFER_RECIPIENT_PRIVATE_KEY_FILES;
        }
        '''
    )

    assert evaluated == {
        "privateKeyFiles": [
            "/run/secrets/hub-recipient-current.pem",
            "/run/secrets/hub-recipient-retiring.pem",
        ],
        "environmentValue": (
            "/run/secrets/hub-recipient-current.pem,"
            "/run/secrets/hub-recipient-retiring.pem"
        ),
    }


def test_lx_annotate_hub_transfer_rejects_unbounded_recipient_rotation_set() -> None:
    result = _nix_eval_expr_result(
        '''
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gs-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.transferApi.recipientPrivateKeyFiles = lib.mkForce [
                  "/run/secrets/recipient-1.pem"
                  "/run/secrets/recipient-2.pem"
                  "/run/secrets/recipient-3.pem"
                  "/run/secrets/recipient-4.pem"
                ];
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        '''
    )

    assert result.returncode != 0
    assert "at most two distinct retiring" in result.stderr


def test_lx_annotate_site_transfer_rejects_missing_public_recipient_identity() -> None:
    result = _nix_eval_expr_result(
        '''
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          lib = flake.inputs.nixpkgs.lib;
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.hub.outboundTransfer.recipientPublicKeyFile = lib.mkForce null;
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        '''
    )

    assert result.returncode != 0
    assert "absolute X25519 recipient public-key path" in result.stderr


def test_lx_annotate_central_hub_group_sets_the_hub_contract() -> None:
    evaluated = _live_host_contract()["centralHub"]

    assert evaluated["role"] == "central_hub"
    assert evaluated["hubEnable"] is True
    assert evaluated["transferEnable"] is True


def test_lx_annotate_clustered_mode_rejects_local_runtime_assumptions() -> None:
    result = _nix_eval_expr_result(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = (flake.nixosConfigurations.gc-02.extendModules {
            modules = [
              ({ ... }: {
                services.luxnix.lxAnnotateLocal.runtime.clustered.enable = true;
              })
            ];
          }).config;
        in cfg.system.build.toplevel.drvPath
        """
    )

    assert result.returncode != 0
    assert "runtime.clustered.enable" in result.stderr
    assert "runtime.externalServices.redisUrl" in result.stderr


def test_lx_annotate_clustered_mode_accepts_external_shared_contract() -> None:
    evaluated = _gc_02_extended_contracts()["clusteredShared"]

    assert evaluated["failures"] == []
    assert evaluated["masterKeyFile"] == "/run/secrets/lx-annotate/master-key"
    assert evaluated["database"] == {
        "host": "postgres.lx-annotate.svc.cluster.local",
        "port": 5432,
    }
    assert (
        evaluated["redisUrl"] == "rediss://redis.lx-annotate.svc.cluster.local:6379/1"
    )
    assert evaluated["celeryBroker"]["requireSecureTransport"] is True
    assert evaluated["celeryBroker"]["secureTransportConfirmed"] is False
    assert "postgres-endoreg-setup.service" not in evaluated["bootAfter"]
    assert "postgresql.service" not in evaluated["migrateAfter"]


def test_luxnix_dev_overload_guard_enabled_on_gc_02_dev_laptop() -> None:
    evaluated = _gc_02_contract()["devOverloadGuard"]

    assert evaluated["guard"]["enable"] is True
    assert evaluated["guard"]["staleAgeSeconds"] == 7200
    assert evaluated["guard"]["interval"] == "5min"
    assert evaluated["guard"]["patterns"] == [
        "pytest",
        "py.test",
        "devenv shell -- pytest",
    ]
    assert evaluated["service"]["Type"] == "oneshot"
    assert evaluated["service"]["User"] == "root"
    assert evaluated["service"]["TimeoutStartSec"] == "30s"
    assert evaluated["service"]["CPUQuota"] == "10%"
    assert evaluated["service"]["ExecStart"].endswith("/bin/luxnix-dev-overload-guard")
    assert evaluated["timer"]["OnBootSec"] == "5min"
    assert evaluated["timer"]["OnUnitActiveSec"] == "5min"
    assert any(name.startswith("luxnix-test-lowprio") for name in evaluated["packages"])


def test_luxnix_dev_overload_guard_script_keeps_agents_and_interactive_tests_safe() -> (
    None
):
    source = DEV_OVERLOAD_GUARD_NIX.read_text(encoding="utf-8")

    assert "STALE_AGE_SECONDS = ${toString cfg.staleAgeSeconds}" in source
    assert 'process["tty"] != "?"' in source
    assert "os.killpg(pgid, signal.SIGTERM)" in source
    assert "os.killpg(pgid, signal.SIGKILL)" in source
    assert '"codex"' in source
    assert '"code"' in source
    assert '"zsh"' in source
    assert "devenv shell -- pytest" in source
    assert 'emit("skipped_interactive"' in source
    assert 'emit("skipped_protected"' in source
    assert 'emit("skipped_young"' in source


def test_runtime_exports_ffmpeg_transcode_timeout_to_wheel_services():
    timeouts = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          services = flake.nixosConfigurations.gc-05.config.systemd.services;
        in builtins.map
          (name: services.${name}.environment.FFMPEG_TRANSCODE_TIMEOUT_SECONDS)
          [ "lx-annotate" "lx-annotate-celery-pipeline-worker"
            "lx-annotate-celery-ffmpeg-worker" ]
        """
    )
    assert timeouts == ["86400", "86400", "86400"]


def test_lx_annotate_start_retry_timer_requeues_enabled_long_running_units() -> None:
    evaluated = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          systemd = flake.nixosConfigurations.gc-02.config.systemd;
        in {
          timer = systemd.timers.lx-annotate-start-retry.timerConfig;
          timerWantedBy = systemd.timers.lx-annotate-start-retry.wantedBy;
          serviceType = systemd.services.lx-annotate-start-retry.serviceConfig.Type;
          serviceWantedBy = systemd.services.lx-annotate-start-retry.wantedBy;
        }
        """
    )

    assert evaluated["timer"]["Unit"] == "lx-annotate-start-retry.service"
    assert evaluated["timer"]["OnUnitActiveSec"] == "5m"
    assert evaluated["timerWantedBy"] == ["timers.target"]
    assert evaluated["serviceType"] == "oneshot"
    # Only the timer may trigger the retry; it must not join the boot transaction.
    assert evaluated["serviceWantedBy"] == []


def _retry_units() -> dict[str, Any]:
    return _nix_eval_expr_json(
        """
        let
          pkgs = (builtins.getFlake "__LUXNIX_FLAKE_URI__").inputs.nixpkgs.legacyPackages.x86_64-linux;
          retry = hub: import __RETRY_MODULE__ {
            ctx = {
              inherit pkgs;
              inherit (pkgs) lib;
              cfg.hub.transferApi.enable = hub;
              alwaysWorkerServiceUnits = [ "lx-annotate-celery-pipeline-worker.service" ];
            };
          };
          unit = (retry true).systemd.services.lx-annotate-start-retry;
        in {
          inherit (unit) partOf;
          script = unit.serviceConfig.ExecStart.text;
          site = (retry false).systemd.services.lx-annotate-start-retry.serviceConfig.ExecStart.text;
        }
        """.replace("__RETRY_MODULE__", str(SERVICE_DIR / "subservices/lx-annotate-start-retry.nix"))
    )


def test_retry_respects_maintenance_stops() -> None:
    service = _retry_units()
    assert service["partOf"] == ["lx-annotate-start-retry.timer"]
    script = service["script"]
    assert 'systemctl start --no-block --job-mode=fail "$unit"' in script
    assert 'if [ "$state" = "inactive" ]' in script
    for sweep in (script, service["site"]):
        assert sweep.index("switch-to-configuration.lock") < sweep.index("systemctl show")
        for unit in ("lx-annotate", "lx-annotate-celery-beat", "lx-annotate-celery-pipeline-worker"):
            assert sweep.count(f"{unit}.service") == 1
        assert "reset-failed" not in sweep
        assert "ignore-dependencies" not in sweep
        subprocess.run(["bash", "-n"], input=sweep, text=True, check=True)
    assert "nginx.service" not in service["site"]
    assert "nginx.service" in script


@pytest.mark.skipif(os.getenv("LX_TEST_USER_SYSTEMD") != "1", reason="requires delegated user systemd")
def test_retry_in_private_manager() -> None:
    """Run the evaluated sweep in a disposable user manager with real dependency jobs."""
    assert os.getuid() != 0
    service = _retry_units()
    systemctl = Path(shutil.which("systemctl") or "").resolve()
    manager = systemctl.parent.parent / "lib/systemd/systemd"
    assert manager.is_file()
    name = f"lx-retry-{uuid4().hex}"
    with TemporaryDirectory(dir="/tmp") as directory:
        root = Path(directory)
        # The private manager has no host units. Prefix all targets as an extra guard.
        script = service["site"].replace("lx-annotate", name)
        script = script.replace("/run/nixos/switch-to-configuration.lock", f"{root}/switch.lock")
        script, count = re.subn(r"/nix/store/[^/]+/bin/systemctl ", f"{systemctl} --user ", script)
        assert count == 2 and "lx-annotate" not in script
        (root / "retry").write_text(script)
        timer = service["partOf"][0].replace("lx-annotate", name)
        (root / "default.target").write_text("[Unit]\nDefaultDependencies=no\n")
        (root / timer).write_text(
            "[Unit]\nDefaultDependencies=no\n[Timer]\nOnActiveSec=100ms\n"
            "OnUnitActiveSec=1s\nAccuracySec=10ms\n"
        )
        bash = shutil.which("bash")
        (root / f"{name}-start-retry.service").write_text(
            f"[Unit]\nDefaultDependencies=no\nStartLimitIntervalSec=0\nPartOf={timer}\n[Service]\nType=oneshot\n"
            f"ExecStart={bash} {root}/retry\nExecStartPost={bash} -c 'echo ok >> {root}/ticks'\n"
        )
        # Accelerated intervals would trip the default 5 starts per 10s on these gates.
        for gate in ("mount", "secret"):
            (root / f"{gate}.service").write_text(
                "[Unit]\nDefaultDependencies=no\nStartLimitIntervalSec=0\n[Service]\nType=oneshot\n"
                f"ExecStart={bash} -c 'test -e {root}/{gate}'\n"
            )
        for suffix in ("", "-celery-beat", "-celery-pipeline-worker"):
            (root / f"{name}{suffix}.service").write_text(
                "[Unit]\nDefaultDependencies=no\nRequires=mount.service secret.service\n"
                "After=mount.service secret.service\n[Service]\nType=oneshot\nRemainAfterExit=yes\n"
                f"ExecStart={bash} -c 'echo started >> {root}/{name}{suffix}.starts'\n"
            )
        subprocess.run(
            ["systemd-run", "--user", "--expand-environment=no", "--pipe", "--collect", "--wait", "-p", "Delegate=yes",
             "-p", "RuntimeMaxSec=60", f"--unit={name}", bash, "-ec", _RETRY_REHEARSAL,
             name, directory, str(manager), timer],
            check=True, timeout=70,
        )


_RETRY_REHEARSAL = r"""
cd "$1"
export XDG_RUNTIME_DIR="$1" SYSTEMD_UNIT_PATH="$1" SYSTEMD_GENERATOR_PATH=""
export DBUS_SESSION_BUS_ADDRESS="unix:path=$1/nobus"
"$2" --user --log-target=console &
manager=$!
trap 'kill -KILL "$manager" || :; wait "$manager" || :' EXIT
until test -S systemd/private; do kill -0 "$manager"; sleep .1; done
units=("$0.service" "$0-celery-beat.service" "$0-celery-pipeline-worker.service")
touch secret ticks
wait_ticks() {
    target=$(( $(wc -l < ticks) + 3 ))
    while (( $(wc -l < ticks) < target )); do sleep .1; done
}
systemctl --user start "$3"
wait_ticks
for unit in "${units[@]}"; do test ! -e "${unit%.service}.starts"; done
unlink secret
touch mount
wait_ticks
for unit in "${units[@]}"; do test ! -e "${unit%.service}.starts"; done
touch secret
wait_ticks
for unit in "${units[@]}"; do
    systemctl --user is-active "$unit"
    test "$(wc -l < "${unit%.service}.starts")" = 1
done
systemctl --user stop "$3"
systemctl --user stop "${units[@]}"
sleep 2.5
for unit in "${units[@]}"; do
    test "$(systemctl --user show "$unit" -p ActiveState --value)" = inactive
    test "$(wc -l < "${unit%.service}.starts")" = 1
done
systemctl --user start "$3"
wait_ticks
for unit in "${units[@]}"; do
    systemctl --user is-active "$unit"
    test "$(wc -l < "${unit%.service}.starts")" = 2
done
"""
