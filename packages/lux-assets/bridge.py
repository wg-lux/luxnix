"""Run inside the installed LX-Annotate Django process, never a separate ORM."""

import os
import re
import stat
import subprocess
from pathlib import Path
from io import StringIO

from django.conf import settings
from django.core.files import File
from django.core.management import call_command
from django.db import transaction
from endoreg_db.models.administration.ai.ai_model import AiModel
from endoreg_db.models.label.label_set import LabelSet
from endoreg_db.models.metadata.model_meta import ModelMeta
from endoreg_db.utils.hashs import get_file_hash
from endoreg_db.utils.paths import get_runtime_paths


def protected(root, path):
    if not path.is_absolute() or path == root or not path.is_relative_to(root):
        raise ValueError("Asset path must be below LX_RUNTIME_ROOT")
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Asset paths must be canonical and symlink-free")
    return path


def verify(meta, pin):
    if (
        meta.model.model_type.name != pin["model_type"]
        or meta.labelset.name != pin["labelset"]
        or str(meta.labelset.version) != str(pin["labelset_version"])
        or get_file_hash(meta.weights) != pin["sha256"]
    ):
        raise ValueError("Model version conflicts with the pinned metadata or weights")


@transaction.atomic
def register_model(paths, pin):
    model = AiModel.objects.select_for_update().get(
        name=pin["name"], model_type__name=pin["model_type"]
    )
    identity = dict(name=pin["name"], version=pin["version"], model=model)
    existing = ModelMeta.objects.filter(**identity).first()
    if existing is not None:
        verify(existing, pin)
        return
    source = protected(paths.weights_import, paths.weights_import / pin["source"])
    if source.suffix not in {".safetensors", ".pth", ".pt"} or not stat.S_ISREG(
        source.lstat().st_mode
    ):
        raise ValueError("Expected a regular model weights file")
    labels = LabelSet.objects.get(name=pin["labelset"], version=pin["labelset_version"])
    # Preserve the format suffix for inference. register_ai_model drops it,
    # while create_from_file would also change the active model.
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as weights:
        size = os.fstat(weights.fileno()).st_size
        if not size or get_file_hash((weights, size)) != pin["sha256"]:
            raise ValueError("Model SHA-256 mismatch")
        filename = f"{model.name}_v{pin['version']}{source.suffix}"
        meta = ModelMeta.objects.create(
            **identity, labelset=labels, weights=File(weights, name=filename)
        )
        verify(meta, pin)


def snapshot_vocabulary(source, target, digest):
    from endoreg_db.services.studies.vocabulary import read_study_vocabulary_bytes
    from endoreg_db.utils.file_operations import atomic_create_file
    from endoreg_db.utils.hashs import get_bytes_hash
    from lx_dtypes.models.interface.study_vocabulary import (
        parse_study_vocabulary_overrides,
    )

    raw = read_study_vocabulary_bytes(source)
    if get_bytes_hash(raw) != digest:
        raise ValueError("Study vocabulary SHA-256 mismatch")
    try:
        parse_study_vocabulary_overrides(raw.decode("utf-8"))
    except (TypeError, ValueError):
        raise ValueError("Invalid study vocabulary") from None
    if not target.exists():
        atomic_create_file(destination=target, content=[raw], file_mode=0o600)
    if read_study_vocabulary_bytes(target) != raw:
        raise ValueError("Vocabulary snapshot changed")


def deploy_vocabulary(root, pin):
    from endoreg_db.services.studies.vocabulary import host_study_vocabulary

    parent = protected(root, Path(os.environ["LX_DTYPES_TERMINOLOGY_IMPORT_ROOT"]))
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*\.ya?ml", pin["source"]):
        raise ValueError("Invalid vocabulary source name")
    digest = pin["sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid vocabulary digest")
    target = protected(root, parent / f"lux-{digest}.yml")
    if (
        Path(settings.LX_DTYPES_TERMINOLOGY_IMPORT_ROOT) != parent
        or Path(settings.LX_DTYPES_STUDY_VOCABULARY_PATH) != target
        or Path(os.environ["LX_DTYPES_STUDY_VOCABULARY_PATH"]) != target
    ):
        raise ValueError("Study vocabulary paths disagree")
    if not target.exists():
        snapshot_vocabulary(parent / pin["source"], target, digest)
    # Re-check installed bytes using the application's reader, even on replay.
    host_study_vocabulary()
    print("Verified study vocabulary", digest)


def terminology_paths(root):
    from lx_dtypes.terminology.terminology_loader import get_terminology_service

    parent = protected(root, Path(os.environ["LX_DTYPES_TERMINOLOGY_IMPORT_ROOT"]))
    registry = protected(root, Path(os.environ["LX_DTYPES_KB_REGISTRY"]))
    service = get_terminology_service()
    if service.registry_path != registry:
        raise ValueError("LX-Annotate and lx-dtypes registry paths disagree")
    return parent, service


def deploy(plan, helper):
    paths = get_runtime_paths()
    root = paths.runtime_root
    if root != Path(plan["root"]) or root != Path(os.environ["LX_RUNTIME_ROOT"]):
        raise ValueError("Deployment and EndoReg runtime roots disagree")
    if not root.is_dir() or Path(settings.MEDIA_ROOT) != paths.storage:
        raise ValueError("Missing or inconsistent application storage")
    for path in (paths.weights, paths.weights_import):
        protected(root, path)
    if plan.get("studyVocabulary") is not None:
        deploy_vocabulary(root, plan["studyVocabulary"])
    if plan["dtypes"]:
        parent, service = terminology_paths(root)
        for pin in plan["dtypes"]:
            subprocess.run(
                [helper, "snapshot", parent, pin["source"], pin["sha256"]],
                check=True,
            )
            service.register_local(
                pin["name"],
                pin["version"],
                input_dirs=[parent / ("lux-" + pin["sha256"])],
            )
            if pin["importModelCatalog"]:
                # Keep the clinical catalogue and unrelated site records out of scope.
                package = service.load(pin["name"], pin["version"])
                if (
                    package.config.package_kind != "application_data"
                    or not package.reference_catalog
                ):
                    raise ValueError(
                        "Model definitions require an application_data catalogue"
                    )
                call_command(
                    "import_reference_catalog",
                    module=pin["name"],
                    module_version=pin["version"],
                    record_types=["ai_model", "label_set"],
                    verify=True,
                    stdout=StringIO(),
                )
            print("Verified package", pin["name"], pin["version"])
    for pin in plan["models"]:
        register_model(paths, pin)
        print("Verified model", pin["name"], pin["version"])


def terminology_release(request, helper):
    """Validate all inputs before additive registration. Never select a bundle."""
    from lx_dtypes.models.interface.KnowledgeBaseResolver import load_knowledge_base

    root = get_runtime_paths().runtime_root
    parent, service = terminology_paths(root)
    if Path(settings.LX_DTYPES_TERMINOLOGY_IMPORT_ROOT) != parent:
        raise ValueError("Terminology runtime paths disagree")
    if request["phase"] == "verify":
        from endoreg_db.services.studies.vocabulary import host_study_vocabulary

        expected = request["vocabulary"]
        selected = getattr(settings, "LX_DTYPES_STUDY_VOCABULARY_PATH", None)
        if str(selected or "") != (
            str(parent / f"lux-{expected}.yml") if expected else ""
        ):
            raise ValueError("Django vocabulary selection differs from the release")
        host_study_vocabulary()
        for pin in request["packages"]:
            service.load(pin["name"], pin["version"])
        return
    store = Path(request["store"])
    if digest := request["vocabulary"]:
        target = protected(root, parent / f"lux-{digest}.yml")
        snapshot_vocabulary(store / "site.yml", target, digest)
    packages = []
    for pin in request["packages"]:
        name, version, digest = pin["name"], pin["version"], pin["sha256"]
        subprocess.run(
            [helper, "snapshot-from", parent, store / f"{name}@{version}", digest],
            check=True,
        )
        snapshot = parent / ("lux-" + digest)
        kb = load_knowledge_base(name, version=version, input_dirs=[snapshot])
        if kb.config.package_kind not in {"terminology", "report_templates"}:
            raise ValueError("Unsupported clinical package kind")
        packages.append((name, version, snapshot))
    if request["phase"] == "publish":
        for name, version, snapshot in packages:
            service.register_local(name, version, input_dirs=[snapshot])
            service.load(name, version)
