"""LX-Annotate consumes paths; LuxNix owns either encrypted storage layout."""

import pytest

from nix_eval_helpers import eval_json


@pytest.mark.parametrize("host", ["s-02"])
def test_boot_storage_without_annotate_has_no_application_key(host):
    assert eval_json(
        """
        let c = (builtins.getFlake "__LUXNIX_FLAKE_URI__").nixosConfigurations.HOST.config;
        in {
          inherit (c.luxnix.storage.operatorUnlocked) enable layout;
          annotate = c.services.luxnix.lxAnnotateLocal.enable;
          localKey = c.roles.managed-secrets.customSecrets ? lx_annotate_master_key_local;
        }
        """.replace("HOST", host)
    ) == {"enable": True, "layout": "boot-luks", "annotate": False, "localKey": False}


@pytest.mark.parametrize(
    "host,layout",
    [
        ("gc-02", "boot-luks"),
        ("gc-10", "boot-luks"),
        ("gc-10", "legacy-containers"),
        ("s-01", "boot-luks"),
    ],
)
def test_storage_layout_is_owned_by_luxnix(host, layout):
    state = eval_json(
        """
      let f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          host = f.nixosConfigurations.HOST;
          c = if "LAYOUT" == "legacy-containers" then (host.extendModules {
            modules = [{ luxnix.storage.operatorUnlocked.layout = f.inputs.nixpkgs.lib.mkForce "legacy-containers"; }];
          }).config else host.config;
          app = c.services.luxnix.lxAnnotateLocal;
      in {
        layout = c.luxnix.storage.operatorUnlocked.layout;
        path = app.runtime.encryptedDataDir;
        upstreamPath = c.services.lx-annotate.dataDir;
        upstreamCompatPath = c.services.lx-annotate.encryptedDataDir;
        mounts = c.systemd.services.lx-annotate.unitConfig.RequiresMountsFor;
        inherit (c.systemd.services.lx-annotate) requires bindsTo wants;
        ownsUnlock = c.systemd.services ? lx-annotate-encrypted-data;
        generator = c.roles.managed-secrets.customSecrets.lx_annotate_master_key_local.generator;
        failures = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
      }
    """.replace("HOST", host).replace("LAYOUT", layout)
    )
    assert state["layout"] == layout
    assert state["path"] == state["upstreamPath"] == state["upstreamCompatPath"]
    assert state["path"] in state["mounts"]
    assert not state["ownsUnlock"]
    assert state["failures"] == []
    assert "luxnix-storage-check-lx-annotate.service" in state["requires"]
    if layout == "boot-luks":
        assert "-.mount" in state["bindsTo"]
        assert set(state["bindsTo"]) <= set(state["requires"])
        assert "restore the existing key" in state["generator"]
        assert "openssl" not in state["generator"]
    else:
        assert r"var-lib-lx\x2dannotate.mount" in state["bindsTo"]
