# Purpose: Define only the lx-annotate-migrate.service unit.
# Command: Schema migration with guarded legacy-history repair, then backend PTS backfill.
{ ctx }:
with ctx;
let
  migrateWithLegacyHistoryFallback = pkgs.writeShellScript "lx-annotate-migrate-with-legacy-history-fallback" ''
    set -euo pipefail
    require_timelines=${lib.boolToString cfg.runtime.requireVideoTimelineBackfill}
    background_timelines=${
      lib.boolToString (
        cfg.runtime.deploymentRole == "site_node" && !cfg.runtime.requireVideoTimelineBackfill
      )
    }

    ${effectiveRuntimePackage}/bin/lx-annotate-manage check_migration_compatibility
    migrate_schema_and_timelines() {
      if "$background_timelines"; then
        # The app's migrate command also scans media. The normal Celery schedule
        # recovers per-video timelines independently of database schema readiness.
        ${effectiveRuntimePackage}/bin/lx-annotate-manage shell --command \
          'from django.core.management import call_command; from django.core.management.commands.migrate import Command; call_command(Command(), interactive=False)'
        return
      fi
      if ${effectiveRuntimePackage}/bin/lx-annotate-manage migrate --noinput; then
        return 0
      else
        migration_status=$?
      fi
      if [ "$migration_status" -eq 3 ] && ! "$require_timelines"; then
        echo "Video timeline backfill deferred by host policy; schema migration succeeded." >&2
        exit 0
      fi
      return "$migration_status"
    }
    if migrate_schema_and_timelines; then
      :
    else
      migration_status=$?
      # LX-Annotate reserves 3 for its post-schema presentation timestamp backfill.
      if [ "$migration_status" -eq 3 ]; then
        echo "Video timestamp backfill failed; schema-history repair is not applicable." >&2
        exit "$migration_status"
      fi

      echo "Initial migration failed; attempting reviewed legacy migration-history repair." >&2
      ${effectiveRuntimePackage}/bin/lx-annotate-manage check_migration_compatibility
      ${effectiveRuntimePackage}/bin/lx-annotate-manage shell --command \
        'from django.core.management import call_command; call_command("repair_legacy_migration_history", apply=True)'
      migrate_schema_and_timelines
    fi

    # Required for published wheels predating the application's migration hook.
    # The backend is idempotent when the application already recovered timelines.
    if "$require_timelines"; then
      exec ${effectiveRuntimePackage}/bin/lx-annotate-manage backfill_video_timelines --apply
    elif ! "$background_timelines" && ! ${effectiveRuntimePackage}/bin/lx-annotate-manage backfill_video_timelines --apply; then
      echo "Video timeline backfill deferred by host policy; unresolved videos remain unavailable." >&2
    fi
  '';
in
{
  systemd.services.lx-annotate-migrate = mkLxAnnotateAppService {
    description = "Run LX-Annotate database migrations";
    before = [
      "lx-annotate-master-key-check.service"
      "lx-annotate.service"
    ];
    stopIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = migrateWithLegacyHistoryFallback;
      TimeoutStartSec = "2h";
    };
  };
}
