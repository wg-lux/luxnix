"""Public Autoconf import helpers without eager pipeline imports."""

from typing import TYPE_CHECKING

from ..._lazy_exports import package_hooks as _package_hooks
from ..._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from ..errors import AnsibleFactFormatError
    from .ansible_facts import load_all_host_facts
    from .ansible_inventory import load_inventory_hostfile
    from .main import (
        build_home_merged_variables,
        build_system_merged_variables,
        import_source_data,
    )

__all__ = [
    "AnsibleFactFormatError",
    "import_source_data",
    "build_system_merged_variables",
    "build_home_merged_variables",
    "load_all_host_facts",
    "load_inventory_hostfile",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    AnsibleFactFormatError="..errors",
    import_source_data=".main",
    build_system_merged_variables=".main",
    build_home_merged_variables=".main",
    load_all_host_facts=".ansible_facts",
    load_inventory_hostfile=".ansible_inventory",
)
