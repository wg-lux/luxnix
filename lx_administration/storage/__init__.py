"""Public, lazily loaded storage-management API."""

from typing import TYPE_CHECKING

from .._lazy_exports import package_hooks as _package_hooks
from .._lazy_exports import public_names as public_names, resolve_lazy_export as resolve_lazy_export

if TYPE_CHECKING:
    from .envelope import EnvelopeMetadata
    from .manager import (
        HubStorageClientContract,
        HubStorageNodePeerContract,
        StorageManager,
        StorageNodeContract,
        conf_filepath,
        generate_storage_directory_tree,
        initialize_storage_manager_from_env,
        legacy_conf_filepath,
    )
    from .mounting import (
        drive_with_serial_available,
        external_drive_requires_mount,
        find_device_by_serial,
        mount_drive,
        unmount_drive,
    )

__all__ = [
    "HubStorageClientContract",
    "HubStorageNodePeerContract",
    "StorageManager",
    "StorageNodeContract",
    "EnvelopeMetadata",
    "conf_filepath",
    "legacy_conf_filepath",
    "generate_storage_directory_tree",
    "initialize_storage_manager_from_env",
    "external_drive_requires_mount",
    "find_device_by_serial",
    "drive_with_serial_available",
    "mount_drive",
    "unmount_drive",
]

__getattr__, __dir__ = _package_hooks(
    globals(),
    HubStorageClientContract=".manager",
    HubStorageNodePeerContract=".manager",
    StorageManager=".manager",
    StorageNodeContract=".manager",
    EnvelopeMetadata=".envelope",
    conf_filepath=".manager",
    legacy_conf_filepath=".manager",
    generate_storage_directory_tree=".manager",
    initialize_storage_manager_from_env=".manager",
    external_drive_requires_mount=".mounting",
    find_device_by_serial=".mounting",
    drive_with_serial_available=".mounting",
    mount_drive=".mounting",
    unmount_drive=".mounting",
)
