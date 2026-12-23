"""Shared support for lightweight public package facades."""

from importlib import import_module
from typing import Any, Callable, Mapping, MutableMapping


LazyExports = Mapping[str, tuple[str, str]]


def resolve_lazy_export(
    name: str,
    *,
    package_name: str,
    exports: LazyExports,
    namespace: MutableMapping[str, Any],
) -> object:
    """Resolve and cache one named public export from a relative module."""
    try:
        module_name, attribute_name = exports[name]
    except KeyError as error:
        message = f"module {package_name!r} has no attribute {name!r}"
        raise AttributeError(message) from error

    value = getattr(import_module(module_name, package_name), attribute_name)
    namespace[name] = value
    return value


def public_names(namespace: Mapping[str, object], exports: LazyExports) -> list[str]:
    """Return normal module names plus its declared lazy exports."""
    return sorted((*namespace, *exports))


def package_hooks(
    namespace: MutableMapping[str, Any], **sources: str
) -> tuple[Callable[[str], object], Callable[[], list[str]]]:
    """Bind lazy attribute access and discovery to the same package exports."""
    exports = {name: (source, name) for name, source in sources.items()}

    def __getattr__(name: str) -> object:
        return resolve_lazy_export(name, package_name=namespace["__name__"], exports=exports, namespace=namespace)

    def __dir__() -> list[str]:
        return public_names(namespace, exports)

    return __getattr__, __dir__
