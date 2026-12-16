# Purpose: Validate reviewed evidence even while automatic migration is disabled.
# Command: rotate_identity_salt without write flags, requested manually.
{ ctx }:
with ctx;
{
  systemd.services.lx-annotate-identity-salt-preview =
    mkIf (cfg.django.identitySaltKeyringFile != null)
      (mkIdentitySaltService {
        apply = false;
      });
}
