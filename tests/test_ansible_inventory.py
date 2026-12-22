from __future__ import annotations

import importlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from lx_administration.models.ansible.inventory import AnsibleInventory


def test_inventory_host_has_no_implicit_managed_subnet() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    host = inventory_module.AnsibleInventoryHost(
        hostname="node-01",
        ansible_host="10.20.30.4",
    )

    assert host.subnet is None
    with pytest.raises(ValueError, match="subnet is required"):
        host.validate_ansible_host()


def test_inventory_loader_rejects_invalid_explicit_subnet(tmp_path) -> None:
    hosts_file = tmp_path / "hosts.ini"
    hosts_file.write_text("[all]\nnode-01 ansible_host=10.20.30.4\n")

    with pytest.raises(ValueError, match="three-octet IPv4 prefix"):
        AnsibleInventory.load_from_hosts_ini(hosts_file, subnet="10.20.nope.")


def test_inventory_group_and_role_names_use_exact_identity() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    inventory = AnsibleInventory(
        groups=[inventory_module.AnsibleInventoryGroup(name="active_clients")],
        roles=[inventory_module.AnsibleInventoryRole(name="ssl_cert")],
    )

    assert inventory.group_name_exists("active_clients")
    assert inventory.role_name_exists("ssl_cert")
    assert not inventory.group_name_exists("active")
    assert not inventory.role_name_exists("ssl")

    with pytest.raises(ValueError, match="Unknown inventory group 'active'"):
        inventory.get_group_by_name("active", logger=Mock())
    with pytest.raises(ValueError, match="Unknown inventory role 'ssl'"):
        inventory.get_role_by_name("ssl", logger=Mock())

    assert inventory.get_group_names() == ["active_clients"]
    assert inventory.get_role_names() == ["ssl_cert"]


def test_inventory_name_lookup_rejects_duplicate_exact_names() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    inventory = AnsibleInventory(
        groups=[
            inventory_module.AnsibleInventoryGroup(name="duplicate"),
            inventory_module.AnsibleInventoryGroup(name="duplicate"),
        ]
    )

    with pytest.raises(ValueError, match="Multiple groups found with name duplicate"):
        inventory.get_group_by_name("duplicate", logger=Mock())


def test_inventory_membership_deduplication_preserves_precedence_order() -> None:
    inventory = AnsibleInventory()
    inventory.add_host_by_name("node-01")

    for group_name in ("all", "base", "override", "base"):
        inventory.add_group_to_host("node-01", group_name)

    host = inventory.get_host_by_name("node-01")
    assert host is not None
    assert host.ansible_group_names == ["all", "base", "override"]


def test_inventory_merge_uses_declared_group_order_then_host() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    host = inventory_module.AnsibleInventoryHost(
        hostname="node-01",
        ansible_group_names=["base", "override", "base"],
        vars={"host_luxnix": {"host": True}},
    )
    inventory = AnsibleInventory(
        all=[host],
        groups=[
            inventory_module.AnsibleInventoryGroup(
                name="base", vars={"group_luxnix": {"source": "base"}}
            ),
            inventory_module.AnsibleInventoryGroup(
                name="override", vars={"group_luxnix": {"source": "override"}}
            ),
        ],
    )

    merged = inventory.export_merged_host_vars("node-01")
    group_luxnix = merged["group_luxnix"]

    assert isinstance(group_luxnix, dict)
    assert group_luxnix["source"] == "override"
    assert merged["host_luxnix"] == {"host": True}


def test_inventory_merge_resolves_transitive_group_dependencies() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    inventory = AnsibleInventory(
        all=[
            inventory_module.AnsibleInventoryHost(
                hostname="node-01",
                ansible_group_names=["base"],
                vars={"precedence": "host"},
            )
        ],
        groups=[
            inventory_module.AnsibleInventoryGroup(
                name="base",
                vars={"ansible_groups": ["shared"], "base_loaded": True},
            ),
            inventory_module.AnsibleInventoryGroup(
                name="shared",
                vars={"shared_loaded": True, "precedence": "group"},
            ),
        ],
    )

    merged = inventory.export_merged_host_vars("node-01")

    assert merged["base_loaded"] is True
    assert merged["shared_loaded"] is True
    assert merged["precedence"] == "host"


def test_role_vars_do_not_reach_host_configuration() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    inventory = AnsibleInventory(
        all=[
            inventory_module.AnsibleInventoryHost(
                hostname="node-01", ansible_group_names=["service"]
            )
        ],
        groups=[inventory_module.AnsibleInventoryGroup(name="service")],
        roles=[
            inventory_module.AnsibleInventoryRole(
                name="service", vars={"role_cert_dest": "/etc/example"}
            )
        ],
    )

    merged = inventory.export_merged_host_vars("node-01")

    assert "role_cert_dest" not in merged


@pytest.mark.parametrize("source", ["host", "group"])
def test_retired_ansible_roles_membership_is_rejected(source) -> None:
    from lx_administration.models.ansible.inventory import (
        AnsibleInventoryGroup,
        AnsibleInventoryHost,
    )

    host = AnsibleInventoryHost(hostname="node-01", ansible_group_names=["base"])
    group = AnsibleInventoryGroup(name="base")
    {"host": host, "group": group}[source].vars["ansible_roles"] = ["service"]
    inventory = AnsibleInventory(all=[host], groups=[group])

    with pytest.raises(ValueError, match="ansible_roles, which is no longer supported"):
        inventory.export_merged_host_vars("node-01")


@pytest.mark.parametrize("source", ["host", "group"])
def test_role_nix_sections_in_host_or_group_vars_are_rejected(source) -> None:
    from lx_administration.models.ansible.inventory import (
        AnsibleInventoryGroup,
        AnsibleInventoryHost,
    )

    host = AnsibleInventoryHost(hostname="node-01", ansible_group_names=["base"])
    group = AnsibleInventoryGroup(name="base")
    {"host": host, "group": group}[source].vars["role_luxnix"] = {"a.enable": "true"}
    inventory = AnsibleInventory(all=[host], groups=[group])

    with pytest.raises(ValueError, match=r"declares Nix configuration \(role_luxnix\)"):
        inventory.export_merged_host_vars("node-01")


@pytest.mark.parametrize("section", ["luxnix", "roles", "services", "nixos", "imports"])
def test_role_vars_with_nix_sections_are_rejected(tmp_path, section) -> None:
    role_dir = tmp_path / "roles" / "service" / "vars"
    role_dir.mkdir(parents=True)
    (role_dir / "main.yml").write_text(f"service_{section}: {{}}\n")

    with pytest.raises(ValueError, match=f"role service declares Nix configuration \\(role_{section}\\)"):
        AnsibleInventory().load_roles(tmp_path)


def test_invalid_group_membership_list_is_rejected() -> None:
    inventory_module = importlib.import_module(
        "lx_administration.models.ansible.inventory"
    )
    inventory = AnsibleInventory(
        all=[
            inventory_module.AnsibleInventoryHost(
                hostname="node-01", ansible_group_names=["base"]
            )
        ],
        groups=[
            inventory_module.AnsibleInventoryGroup(
                name="base", vars={"ansible_groups": [1]}
            )
        ],
    )

    with pytest.raises(ValueError, match="group base ansible_groups"):
        inventory.export_merged_host_vars("node-01")


@pytest.mark.parametrize('source', ['host', 'group'])
def test_unknown_dependency_is_rejected_without_creating_definition(source):
    from lx_administration.models.ansible.inventory import (
        AnsibleInventoryGroup, AnsibleInventoryHost,
    )
    host = AnsibleInventoryHost(hostname='node-01', ansible_group_names=['base'])
    group = AnsibleInventoryGroup(name='base')
    objects = {'host': host, 'group': group}
    objects[source].vars['ansible_groups'] = ['bas']
    inventory = AnsibleInventory(all=[host], groups=[group])
    with pytest.raises(ValueError, match='Unknown inventory'):
        inventory.export_merged_host_vars('node-01')
    assert inventory.get_group_names() == ['base']


def test_loading_explicit_group_and_role_sources_creates_definitions(tmp_path):
    inventory_dir = tmp_path / 'inventory'
    group_dir = inventory_dir / 'group_vars'
    group_dir.mkdir(parents=True)
    (group_dir / 'declared.yml').write_text('group_luxnix: {enabled: true}\n')
    role_dir = inventory_dir / 'role_vars' / 'declared-role' / 'vars'
    role_dir.mkdir(parents=True)
    (role_dir / 'main.yml').write_text('declared-role_cert_dest: /etc/example\n')
    inventory = AnsibleInventory()
    inventory.load_group_vars(inventory_dir)
    inventory.load_role_vars(inventory_dir)
    assert inventory.get_group_by_name('declared').vars['group_luxnix']['enabled']
    assert inventory.get_role_by_name('declared-role').vars["role_cert_dest"] == "/etc/example"


def test_inventory_without_all_header_loads_implicit_all_group(tmp_path):
    hosts = tmp_path / 'inventory' / 'hosts.ini'
    hosts.parent.mkdir()
    hosts.write_text('[clients]\nnode-01 ansible_host=10.20.30.4\n')
    inventory = AnsibleInventory.load_from_hosts_ini(hosts, subnet='10.20.30.')
    assert inventory.get_group_by_name('all').name == 'all'
    assert inventory.export_merged_host_vars('node-01')['group_luxnix']


def test_secret_roles_are_the_roles_that_declare_a_password_file(tmp_path) -> None:
    for role, text in {
        "web": "web_password_filename: SCRT_roles_system_password_web_password\n",
        "managed": "managed_admin_password_file_source: /etc/example\n",
        "empty": "---\n",
    }.items():
        vars_dir = tmp_path / "roles" / role / "vars"
        vars_dir.mkdir(parents=True)
        (vars_dir / "main.yml").write_text(text)
    inventory = AnsibleInventory()
    inventory.load_roles(tmp_path)

    assert inventory.get_secret_role_names() == ["web"]


def test_canonical_secret_roles() -> None:
    inventory = AnsibleInventory()
    inventory.load_roles(Path(__file__).resolve().parents[1] / "ansible")

    assert inventory.get_secret_role_names() == [
        "keycloak_host",
        "nextcloud_host",
        "nginx_host",
        "postgres_host_main",
    ]
