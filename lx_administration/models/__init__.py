"""Lazy public API for the administration data models."""

from typing import TYPE_CHECKING

from .._lazy_exports import package_hooks as _package_hooks
from .._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .ansible.facts import AnsibleFactsModel
    from .ansible.inventory import AnsibleInventoryGroup, AnsibleInventoryHost
    from .ansible.merged_host_vars import MergedHostVars
    from .facts import HostConfigModel
    from .hardware import BiosModel, NetworkInterfaceModel
    from .vault import AnsibleCfg, Secret, Vault

__all__ = [
    "AnsibleFactsModel",
    "BiosModel",
    "NetworkInterfaceModel",
    "HostConfigModel",
    "AnsibleInventoryHost",
    "AnsibleInventoryGroup",
    "MergedHostVars",
    "Vault",
    "Secret",
    "AnsibleCfg",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    AnsibleFactsModel=".ansible.facts",
    BiosModel=".hardware",
    NetworkInterfaceModel=".hardware",
    HostConfigModel=".facts",
    AnsibleInventoryHost=".ansible.inventory",
    AnsibleInventoryGroup=".ansible.inventory",
    MergedHostVars=".ansible.merged_host_vars",
    Vault=".vault",
    Secret=".vault",
    AnsibleCfg=".vault",
)
