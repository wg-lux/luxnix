"""Public, lazily loaded password utilities."""

from typing import TYPE_CHECKING

from .._lazy_exports import package_hooks as _package_hooks
from .._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .generator import PasswordGenerator

__all__ = ["PasswordGenerator"]

__getattr__, __dir__ = _package_hooks(
    globals(),
    PasswordGenerator=".generator",
)
