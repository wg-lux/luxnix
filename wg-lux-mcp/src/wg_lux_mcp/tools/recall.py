"""Recall development knowledge from feature YAML committed at HEAD.

This is repository context, not deployed state. Deployed readiness stays with
``features.py``, which never reads a checkout.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

import yaml

from ..repo import CommittedFile, RepositoryError, committed_files, repository_commit, resolve_repo
from .search import MAX_FILE_BYTES, _query_terms, _source, _text

TRACKING_DIRECTORIES = {"feature-tracking", "feature-tracking/done"}
MAX_REQUIREMENT_CHARS = 40_000
EXCERPT_CHARS = 240


@dataclass(frozen=True)
class CommittedRequirement:
    feature_id: str
    feature_name: str
    requirement_id: str
    title: str
    status: str
    texts: tuple[str, ...]
    content: str
    source: dict[str, object]

    @property
    def heading(self) -> str:
        identity = f"{self.feature_id} {self.feature_name} {self.requirement_id}"
        return f"{identity} {self.title}".lower()


def _scalars(node: yaml.Node) -> list[str]:
    if isinstance(node, yaml.ScalarNode):
        return [" ".join(node.value.split())]
    if isinstance(node, yaml.MappingNode):
        return [text for _, value in node.value for text in _scalars(value)]
    if isinstance(node, yaml.SequenceNode):
        return [text for value in node.value for text in _scalars(value)]
    return []


def _last_line(node: yaml.Node) -> int:
    """Return the final 1-based line; block collections end at the following token."""
    if isinstance(node, yaml.CollectionNode) and not node.flow_style and node.value:
        last = node.value[-1]
        return _last_line(last[1] if isinstance(node, yaml.MappingNode) else last)
    return node.end_mark.line + (1 if node.end_mark.column else 0)


def _fields(node: yaml.Node) -> dict[str, yaml.Node]:
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {key.value: value for key, value in node.value if isinstance(key, yaml.ScalarNode)}


def _value(fields: dict[str, yaml.Node], key: str, default: str = "") -> str:
    node = fields.get(key)
    return node.value if isinstance(node, yaml.ScalarNode) else default


def _requirements(
    repo: str, commit: str, file: CommittedFile, text: str
) -> list[CommittedRequirement]:
    try:
        # Composing keeps line positions and never constructs tagged objects.
        root = yaml.compose(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except yaml.YAMLError as exc:
        raise RepositoryError(f"Invalid committed feature YAML: {file.path}") from exc
    feature = _fields(root) if root is not None else {}
    criteria = feature.get("definition_of_done")
    if not isinstance(criteria, yaml.SequenceNode):
        return []  # Policies, manifests and schemas share the directory.
    lines = text.splitlines()
    result = []
    for node in criteria.value:
        fields = _fields(node)
        start = node.start_mark.line
        end = _last_line(node)
        result.append(
            CommittedRequirement(
                feature_id=_value(feature, "id"),
                feature_name=_value(feature, "name"),
                requirement_id=_value(fields, "id"),
                title=_value(fields, "title"),
                status=_value(
                    _fields(fields["assessment"]) if "assessment" in fields else {},
                    "status",
                    "not_assessed",
                ),
                texts=tuple(_scalars(node)),
                content="\n".join(lines[start:end]),
                source=_source(repo, file, commit, start + 1, end),
            )
        )
    return result


def _load(repo: str) -> tuple[str, list[CommittedRequirement]]:
    root = resolve_repo(repo)
    commit = repository_commit(root)
    requirements: list[CommittedRequirement] = []
    for file in committed_files(root, commit, "feature-tracking"):
        path = PurePosixPath(file.path)
        if str(path.parent) not in TRACKING_DIRECTORIES or path.suffix not in {".yml", ".yaml"}:
            continue
        if file.size > MAX_FILE_BYTES:
            raise RepositoryError(f"Feature YAML exceeds its size limit: {file.path}")
        requirements += _requirements(repo, commit, file, _text(root, file))
    if not requirements:
        raise RepositoryError(f"Repository has no committed feature tracking: {repo}")
    return commit, requirements


def _excerpt(text: str, term: str) -> str:
    start = max(0, text.lower().find(term) - EXCERPT_CHARS // 3)
    return text[start : start + EXCERPT_CHARS]


def recall_features(repo: str, query: str, max_results: int = 5) -> dict[str, object]:
    """Rank committed feature requirements for file paths or terms."""
    if not 1 <= max_results <= 20:
        raise ValueError("max_results must be between 1 and 20")
    terms = _query_terms(query)
    commit, requirements = _load(repo)
    corpus = ["\n".join((item.heading, *item.texts)).lower() for item in requirements]
    # Rare terms identify relevant work better than words used everywhere.
    weights = {
        term: math.log(1 + len(corpus) / max(1, sum(term in text for text in corpus)))
        for term in terms
    }
    scored = []
    for item, text in zip(requirements, corpus, strict=True):
        score = sum(
            weights[term] * (3 if term in item.heading else 1) for term in terms if term in text
        )
        if score:
            scored.append((score, item))
    scored.sort(key=lambda entry: -entry[0])
    rarest = sorted(terms, key=lambda term: -weights[term])
    matches = []
    for score, item in scored[:max_results]:
        excerpts = dict.fromkeys(
            _excerpt(text, term)
            for term in rarest
            for text in [next((t for t in item.texts if term in t.lower()), None)]
            if text is not None
        )
        matches.append(
            {
                "feature_id": item.feature_id,
                "requirement_id": item.requirement_id,
                "title": item.title,
                "status": item.status,
                "score": round(score, 2),
                "excerpts": list(excerpts)[:3],
                "sources": [item.source],
            }
        )
    return {
        "repo": repo,
        "query": query,
        "matches": matches,
        "truncated": len(scored) > max_results,
        "commit": commit,
    }


def get_committed_requirement(repo: str, feature_id: str, requirement_id: str) -> dict[str, object]:
    """Return the committed YAML of one requirement, including its evidence."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", feature_id) or not re.fullmatch(
        r"[a-z][a-z0-9_]*", requirement_id
    ):
        raise ValueError("feature_id and requirement_id must be semantic identifiers")
    for item in _load(repo)[1]:
        if (item.feature_id, item.requirement_id) == (feature_id, requirement_id):
            return {
                "feature_id": feature_id,
                "requirement_id": requirement_id,
                "status": item.status,
                "text": item.content[:MAX_REQUIREMENT_CHARS],
                "truncated": len(item.content) > MAX_REQUIREMENT_CHARS,
                "source": item.source,
            }
    raise RepositoryError(f"Unknown committed requirement: {feature_id}/{requirement_id}")
