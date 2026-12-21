from __future__ import annotations

import functools
from collections.abc import Callable
from typing import ParamSpec, TypeVar

try:
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    LEGACY_MCP = False
except ImportError:  # MCP 1.x, as packaged by NixOS 25.11
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[assignment]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[assignment]

    LEGACY_MCP = True

from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from .auth import KeycloakTokenVerifier
from .config import settings
from .repo import RepositoryError
from .tools import context, features, recall, repos, search

instructions = (
    "Read-only, progressively disclosed development context for explicitly allowlisted "
    "WG-Lux repositories. Start with guidance and discovery tools, then retrieve exact "
    "source only when needed. Never claim that this server can modify files, Git state, "
    "services, or databases."
)

if settings.oauth_enabled:
    mcp = MCPServer(
        "wg-lux-dev",
        instructions=instructions,
        token_verifier=KeycloakTokenVerifier(
            issuer_url=settings.oauth_issuer_url,
            client_id=settings.oauth_client_id,
            algorithms=settings.oauth_jwt_algorithms,
            resource_url=settings.oauth_resource_url,
        ),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.oauth_issuer_url),
            resource_server_url=AnyHttpUrl(settings.oauth_resource_url),
            required_scopes=settings.oauth_required_scopes,
        ),
    )
else:
    mcp = MCPServer("wg-lux-dev", instructions=instructions)

P = ParamSpec("P")
R = TypeVar("R")

# Errors that describe a rejected request (unknown repository, unsafe path, bad argument,
# missing feature). MCP 2.2+ reports only ToolError messages to clients and hides every
# other exception behind a generic "Error executing tool", so these are re-raised as
# ToolError. Anything else stays an unexpected failure and its message stays hidden.
EXPECTED_TOOL_ERRORS: tuple[type[Exception], ...] = (
    RepositoryError,
    features.FeatureResolutionError,
    ValueError,
)


def tool() -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Register a tool whose rejected requests reach the client as readable ToolErrors."""
    register = mcp.tool()

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return func(*args, **kwargs)
            except UnicodeError:
                # A ValueError subclass, but a decoding failure is not a rejected request.
                raise
            except EXPECTED_TOOL_ERRORS as exc:
                raise ToolError(str(exc)) from exc

        register(wrapper)
        return wrapper

    return decorator


@tool()
def list_repositories() -> list[str]:
    """List repository names exposed by this server."""
    return repos.list_repositories()


@tool()
def get_repo_status(repo: str) -> dict[str, object]:
    """Return branch, HEAD commit, and porcelain status for one allowlisted repository."""
    return repos.get_repo_status(repo)


@tool()
def get_recent_commits(repo: str, limit: int = 10) -> list[dict[str, str]]:
    """Return recent commits from an allowlisted repository, newest first."""
    return repos.get_recent_commits(repo, limit)


@tool()
def read_text_file(repo: str, relative_path: str, max_chars: int = 20_000) -> dict[str, object]:
    """Read a bounded UTF-8 file as a fallback after targeted discovery."""
    return repos.read_text_file(repo, relative_path, max_chars)


@tool()
def get_pyproject(repo: str) -> dict[str, object]:
    """Return pyproject.toml as text plus basic existence metadata."""
    return repos.get_pyproject(repo)


@tool()
def inspect_django_migrations(repo: str, app: str) -> list[str]:
    """List migration filenames for a Django app without importing or executing Django."""
    return repos.inspect_django_migrations(repo, app)


@tool()
def search_code(repo: str, query: str, max_results: int = 20) -> dict[str, object]:
    """Find compact, ranked code matches with commit and line provenance."""
    return search.search_code(repo, query, max_results)


@tool()
def find_symbol(repo: str, symbol: str, max_results: int = 20) -> dict[str, object]:
    """Locate Python definitions by simple or class-qualified symbol name."""
    return search.find_symbol(repo, symbol, max_results)


@tool()
def get_related_tests(repo: str, path: str, max_results: int = 20) -> dict[str, object]:
    """Find test files related to a source path, returning compact provenance."""
    return search.get_related_tests(repo, path, max_results)


@tool()
def recall_features(repo: str, query: str, max_results: int = 5) -> dict[str, object]:
    """Recall prior decisions, evidence and blockers for files or terms before searching code.

    Reads feature YAML committed at HEAD, not deployed readiness.
    """
    return recall.recall_features(repo, query, max_results)


@tool()
def get_committed_requirement(repo: str, feature_id: str, requirement_id: str) -> dict[str, object]:
    """Retrieve one recalled requirement from committed YAML with acceptance and evidence."""
    return recall.get_committed_requirement(repo, feature_id, requirement_id)


@tool()
def get_agent_guidance() -> dict[str, object]:
    """Return concise durable instructions for working on WG-Lux projects."""
    return context.get_agent_guidance()


@tool()
def search_project_context(query: str, max_results: int = 10) -> dict[str, object]:
    """Find relevant architectural decisions and project notes."""
    return context.search_project_context(query, max_results)


@tool()
def get_current_work() -> dict[str, object]:
    """Return the current goal, completed work, blockers, evidence, and next steps."""
    return context.get_current_work()


@tool()
def get_decision(decision_id: str) -> dict[str, object]:
    """Retrieve one architectural decision in full."""
    return context.get_decision(decision_id)


@tool()
def list_references() -> list[dict[str, object]]:
    """Return curated external engineering references."""
    return context.list_references()


def _feature_resolver() -> features.FeatureResolver:
    return features.deployed_resolver(
        settings.feature_provider_registry,
        settings.feature_state_root,
    )


@tool()
def list_feature_providers() -> list[dict[str, object]]:
    """List semantic identities for feature providers in the deployed Nix registry."""
    return _feature_resolver().list_feature_providers()


@tool()
def list_features(provider: str) -> list[dict[str, object]]:
    """List compact semantic feature identities for one deployed provider."""
    return _feature_resolver().list_features(provider)


@tool()
def get_feature(provider: str, feature_id: str) -> dict[str, object]:
    """Return the immutable specification and current work without assessment history."""
    return _feature_resolver().get_feature(provider, feature_id)


@tool()
def get_feature_status(provider: str, feature_id: str) -> dict[str, object]:
    """Return the compact current readiness status for one tracked feature."""
    return _feature_resolver().get_feature_status(provider, feature_id)


@tool()
def get_current_feature_work(provider: str, feature_id: str) -> dict[str, object]:
    """Return mutable operational work from the system assessment projection."""
    return _feature_resolver().get_current_work(provider, feature_id)


@tool()
def get_feature_requirement(
    provider: str, feature_id: str, requirement_id: str
) -> dict[str, object]:
    """Retrieve one requirement definition and current assessment without evidence."""
    return _feature_resolver().get_requirement(provider, feature_id, requirement_id)


@tool()
def get_feature_evidence(
    provider: str,
    feature_id: str,
    requirement_id: str,
    offset: int = 0,
    limit: int = 20,
) -> dict[str, object]:
    """Retrieve a bounded page of assessment events carrying detailed evidence."""
    return _feature_resolver().get_feature_evidence(
        provider, feature_id, requirement_id, offset, limit
    )


@tool()
def get_deployed_feature_subject(provider: str, feature_id: str) -> dict[str, object]:
    """Return exact deployed Nix provenance for a semantic feature identity."""
    return _feature_resolver().get_deployed_feature_subject(provider, feature_id)


@tool()
def server_capabilities() -> dict[str, object]:
    """Describe the deliberate security boundary and retrieval strategy."""
    return {
        "mode": "read-only",
        "retrieval": "progressive-disclosure",
        "provenance": ["repository", "path", "commit", "lines"],
        "shell": False,
        "arbitrary_commands": False,
        "filesystem_scope": "allowlisted repositories, deployed feature roots, and packaged context",
        "feature_tracking": {
            "provider_registry": str(settings.feature_provider_registry),
            "state_root": str(settings.feature_state_root),
            "source_of_truth": "deployed Nix provider registry",
            "writes": False,
        },
        "authentication": "keycloak-oauth" if settings.oauth_enabled else "disabled",
        "oauth_issuer": settings.oauth_issuer_url if settings.oauth_enabled else None,
        "oauth_client_id": settings.oauth_client_id if settings.oauth_enabled else None,
        "oauth_required_scopes": settings.oauth_required_scopes if settings.oauth_enabled else [],
        "git_writes": False,
        "database_access": False,
        "service_control": False,
    }
