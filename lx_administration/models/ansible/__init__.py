"""Lazy public API for inventory and Ansible-facts models."""

from typing import TYPE_CHECKING

from ..._lazy_exports import package_hooks as _package_hooks
from ..._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .facts import AnsibleFactsModel
    from ..hardware import BiosModel, NetworkInterfaceModel
    from .inventory import (
        AnsibleInventory,
        AnsibleInventoryGroup,
        AnsibleInventoryHost,
    )
    from .merged_host_vars import MergedHostVars

__all__ = [
    "AnsibleInventory",
    "AnsibleInventoryGroup",
    "AnsibleInventoryHost",
    "AnsibleFactsModel",
    "BiosModel",
    "NetworkInterfaceModel",
    "MergedHostVars",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    AnsibleInventory=".inventory",
    AnsibleInventoryGroup=".inventory",
    AnsibleInventoryHost=".inventory",
    AnsibleFactsModel=".facts",
    BiosModel="..hardware",
    NetworkInterfaceModel="..hardware",
    MergedHostVars=".merged_host_vars",
)
