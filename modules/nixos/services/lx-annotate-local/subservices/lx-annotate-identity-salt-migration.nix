# Purpose: Migrate to the provisioned active generation outside the startup chain.
# Command: rotate_identity_salt migrates verified groups while retaining blocked groups.
{ ctx }:
with ctx;
let
  enabled = cfg.django.automaticIdentitySaltMigration && cfg.django.identitySaltKeyringFile != null;
in
{
  systemd.services.lx-annotate-identity-salt-migration = mkIf enabled (mkIdentitySaltService {
    apply = true;
  });

  systemd.timers.lx-annotate-identity-salt-migration = mkIf enabled {
    description = "Retry LX-Annotate identity salt migration in the background";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "10m";
      OnUnitInactiveSec = "1h";
      RandomizedDelaySec = "1m";
      Unit = "lx-annotate-identity-salt-migration.service";
    };
  };
}
