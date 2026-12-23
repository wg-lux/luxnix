from typing import TYPE_CHECKING

from .._lazy_exports import package_hooks as _package_hooks
from .._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .checkfile import CheckFile, apply_checks, load_check_files
    from .dump import (
        PRIVATE_DIRECTORY_MODE,
        PRIVATE_FILE_MODE,
        ansible_lint,
        dump_yaml,
        format_yaml,
    )
    from .loading import load_unique_yaml, load_unique_yaml_file

__all__ = [
    "CheckFile",
    "load_check_files",
    "apply_checks",
    "dump_yaml",
    "format_yaml",
    "ansible_lint",
    "PRIVATE_DIRECTORY_MODE",
    "PRIVATE_FILE_MODE",
    "load_unique_yaml",
    "load_unique_yaml_file",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    CheckFile=".checkfile",
    load_check_files=".checkfile",
    apply_checks=".checkfile",
    dump_yaml=".dump",
    format_yaml=".dump",
    ansible_lint=".dump",
    PRIVATE_DIRECTORY_MODE=".dump",
    PRIVATE_FILE_MODE=".dump",
    load_unique_yaml=".loading",
    load_unique_yaml_file=".loading",
)
