"""Public, lazily loaded Vault model API."""

from typing import TYPE_CHECKING

from ..._lazy_exports import package_hooks as _package_hooks
from ..._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .admin_passwords import import_admin_passwords, load_admin_passwords
    from .ansible_cfg import AnsibleCfg
    from .manager import Vault
    from .psk import PreSharedKey
    from .secret import Secret
    from .secret_template import SecretTemplate

__all__ = [
    "Vault",
    "PreSharedKey",
    "Secret",
    "SecretTemplate",
    "AnsibleCfg",
    "load_admin_passwords",
    "import_admin_passwords",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    Vault=".manager",
    PreSharedKey=".psk",
    Secret=".secret",
    SecretTemplate=".secret_template",
    AnsibleCfg=".ansible_cfg",
    load_admin_passwords=".admin_passwords",
    import_admin_passwords=".admin_passwords",
)
