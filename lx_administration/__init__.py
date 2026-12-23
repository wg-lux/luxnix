from typing import TYPE_CHECKING

from ._lazy_exports import package_hooks as _package_hooks
from ._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .password import PasswordGenerator
    from .ssh import create_openssh_keys

__all__ = ["create_openssh_keys", "PasswordGenerator"]

__getattr__, __dir__ = _package_hooks(
    globals(),
    create_openssh_keys=".ssh",
    PasswordGenerator=".password",
)
