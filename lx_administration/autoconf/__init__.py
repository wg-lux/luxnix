"""Public, lazily loaded API for the LuxNix Autoconf pipeline."""

from typing import TYPE_CHECKING

from .._lazy_exports import package_hooks as _package_hooks
from .._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .config import (
        AUTOCONF_OPTION_NAMES,
        DEFAULT_CONFIG_PATH,
        AutoconfConfig,
    )
    from .errors import (
        AnsibleFactFormatError,
        AutoconfConfigError,
        AutoconfPipelineError,
        AutoconfSourceError,
        AutoconfSourceNotFoundError,
        AutoconfYamlError,
    )
    from .layout import (
        AnsibleInventoryLayout,
        AutoconfOutputLayout,
        AutoconfSourceLayout,
        NixOutputLayout,
        NixTemplateLayout,
    )
    from .main import run_from_config

__all__ = [
    "AUTOCONF_OPTION_NAMES",
    "AnsibleFactFormatError",
    "AnsibleInventoryLayout",
    "DEFAULT_CONFIG_PATH",
    "AutoconfConfig",
    "AutoconfConfigError",
    "AutoconfOutputLayout",
    "AutoconfSourceLayout",
    "AutoconfPipelineError",
    "AutoconfSourceError",
    "AutoconfSourceNotFoundError",
    "AutoconfYamlError",
    "NixOutputLayout",
    "NixTemplateLayout",
    "run_from_config",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    AUTOCONF_OPTION_NAMES=".config",
    AnsibleFactFormatError=".errors",
    AnsibleInventoryLayout=".layout",
    DEFAULT_CONFIG_PATH=".config",
    AutoconfConfig=".config",
    AutoconfConfigError=".errors",
    AutoconfOutputLayout=".layout",
    AutoconfSourceLayout=".layout",
    AutoconfPipelineError=".errors",
    AutoconfSourceError=".errors",
    AutoconfSourceNotFoundError=".errors",
    AutoconfYamlError=".errors",
    NixOutputLayout=".layout",
    NixTemplateLayout=".layout",
    run_from_config=".main",
)
