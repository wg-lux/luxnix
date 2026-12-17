"""Cross-repository acceptance using LX-Annotate's disposable PostgreSQL fixtures."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest

HELPER = os.environ.get("LUX_ASSETS_BIN")
if not HELPER:
    pytest.skip(
        "Run in the LX-Annotate test environment with LUX_ASSETS_BIN",
        allow_module_level=True,
    )
else:
    from django.conf import settings
    from endoreg_db.utils.paths import get_runtime_paths
    from tests import conftest as app_fixtures

django_db_modify_db_settings = app_fixtures.django_db_modify_db_settings
master_key = app_fixtures.master_key
assert settings.SETTINGS_MODULE == "lx_annotate.settings.settings_test"
deploy = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "packages/lux-assets/bridge.py")
)["deploy"]


@pytest.fixture
def plan():
    paths = get_runtime_paths()
    paths.ensure_directories()
    return {"root": str(paths.runtime_root), "models": [], "dtypes": []}


def test_wrong_root(plan):
    with pytest.raises(ValueError, match="roots disagree"):
        deploy(dict(plan, root="/"), HELPER)


@pytest.fixture
def package_root(plan, monkeypatch, settings):
    from lx_dtypes.terminology.terminology_loader import get_terminology_service

    root = Path(plan["root"])
    imports = root / "terminology" / "custom-imports"
    registry = root / "terminology" / "custom.json"
    monkeypatch.setenv("LX_DTYPES_KB_REGISTRY", str(registry))
    monkeypatch.setenv("LX_DTYPES_TERMINOLOGY_IMPORT_ROOT", str(imports))
    settings.LX_DTYPES_KB_REGISTRY = registry
    get_terminology_service.cache_clear()
    yield imports, registry
    get_terminology_service.cache_clear()


@pytest.fixture
def vocabulary_source(plan, package_root, settings, monkeypatch):
    from endoreg_db.utils.file_operations import atomic_write_file

    imports, _ = package_root
    source = imports / "site.yml"
    settings.LX_DTYPES_TERMINOLOGY_IMPORT_ROOT = imports

    def stage(raw):
        atomic_write_file(destination=source, content=[raw], file_mode=0o600)
        digest = hashlib.sha256(raw).hexdigest()
        target = imports / f"lux-{digest}.yml"
        settings.LX_DTYPES_STUDY_VOCABULARY_PATH = target
        monkeypatch.setenv("LX_DTYPES_STUDY_VOCABULARY_PATH", str(target))
        inventory = subprocess.check_output(
            [HELPER, "pin-vocabulary", source], text=True
        )
        key, value = inventory.split(": ", 1)
        assert key == "luxnix.lxAnnotateLocal.runtime.assets.studyVocabulary"
        plan["studyVocabulary"] = json.loads(value)
        return target

    return stage


def test_vocabulary_is_persistent_and_rechecked(plan, vocabulary_source):
    from django.core.exceptions import ImproperlyConfigured
    from endoreg_db.services.studies.vocabulary import host_study_vocabulary
    from endoreg_db.utils.file_operations import atomic_write_file

    raw = b"schema_version: '1.0'\ngroups:\n  gender: [{value: other, de: Weitere}]\n"
    target = vocabulary_source(raw)
    deploy(plan, HELPER)
    assert host_study_vocabulary().label("gender", "other") == "Weitere"
    assert target.stat().st_mode & 0o777 == 0o600
    atomic_write_file(destination=target.parent / "site.yml", content=[b"changed"])
    deploy(plan, HELPER)
    assert target.read_bytes() == raw
    replacement = vocabulary_source(raw.replace(b"Weitere", b"Andere"))
    deploy(plan, HELPER)
    assert host_study_vocabulary().label("gender", "other") == "Andere"
    assert target.read_bytes() == raw
    atomic_write_file(destination=replacement, content=[raw])
    with pytest.raises(ImproperlyConfigured):
        deploy(plan, HELPER)


def test_vocabulary_rejects_bad_input_before_publication(
    plan, vocabulary_source, settings
):
    from endoreg_db.utils.file_operations import atomic_write_file

    target = vocabulary_source(b"schema_version: '1.0'\ngroups: {invalid: []}\n")
    settings.LX_DTYPES_STUDY_VOCABULARY_PATH = target.parent / "other.yml"
    with pytest.raises(ValueError, match="paths disagree"):
        deploy(plan, HELPER)
    settings.LX_DTYPES_STUDY_VOCABULARY_PATH = target
    with pytest.raises(ValueError, match="Invalid study vocabulary"):
        deploy(plan, HELPER)
    atomic_write_file(destination=target.parent / "site.yml", content=[b"changed"])
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        deploy(plan, HELPER)
    plan["studyVocabulary"]["source"] = "../site.yml"
    with pytest.raises(ValueError, match="Invalid vocabulary source"):
        deploy(plan, HELPER)
    assert not target.exists()


def test_dtype_snapshot(plan, monkeypatch, tmp_path, package_root):
    from lx_dtypes.terminology.terminology_service import TerminologyService

    imports, registry = package_root
    source = imports / "training_preset"
    shutil.copytree(Path(os.environ["LX_DTYPES_EXAMPLE"]), source)
    digest = subprocess.check_output([HELPER, "digest", source], text=True).strip()
    plan["dtypes"].append(
        dict(
            name="training_preset",
            version="1.0.0",
            sha256=digest,
            source=source.name,
            importModelCatalog=False,
        )
    )
    deploy(plan, HELPER)
    before = registry.read_bytes()
    (source / "config.yaml").write_text("changed")
    deploy(plan, HELPER)
    service = TerminologyService(registry_path=registry)
    assert service.active_identity() is None
    assert "training_setup" in service.load("training_preset", "1.0.0").study_preset
    assert registry.read_bytes() == before
    monkeypatch.setenv("LX_DTYPES_TERMINOLOGY_IMPORT_ROOT", str(tmp_path))
    with pytest.raises(ValueError, match="below LX_RUNTIME_ROOT"):
        deploy(plan, HELPER)


@pytest.mark.django_db
@pytest.mark.usefixtures("master_key")
def test_encrypted_registration(plan):
    from endoreg_db.models.administration.ai.ai_model import AiModel
    from endoreg_db.models.administration.ai.model_type import ModelType
    from endoreg_db.models.label.label_set import LabelSet
    from endoreg_db.models.metadata.model_meta import ModelMeta
    from endoreg_db.utils.encryption.encrypted import MAGIC

    model = AiModel.objects.create(
        name="asset_test", model_type=ModelType.objects.create(name="asset_type")
    )
    LabelSet.objects.create(name="asset_labels", version=1)
    source = get_runtime_paths().weights_import / "sample.safetensors"
    source.write_bytes(b"synthetic weight bytes for storage verification")
    entry = subprocess.check_output(
        [HELPER, "pin", source, model.name, "1", "asset_type", "asset_labels", "1"], text=True
    )
    key, payload = entry.split("\n  - ", 1)
    assert key == "luxnix.lxAnnotateLocal.runtime.assets.models:"
    pin = json.loads(payload)
    digest = pin["sha256"]
    assert digest == hashlib.sha256(source.read_bytes()).hexdigest()
    pin["sha256"] = "0" * 64
    plan["models"].append(pin)
    with pytest.raises(ValueError, match="SHA-256"):
        deploy(plan, HELPER)
    assert not ModelMeta.objects.filter(model=model).exists()
    pin["sha256"] = digest
    deploy(plan, HELPER)
    source.unlink()
    deploy(plan, HELPER)
    meta = ModelMeta.objects.get(model=model)
    assert Path(meta.weights.path).suffix == ".safetensors"
    assert Path(meta.weights.path).parent == get_runtime_paths().weights
    assert Path(meta.weights.path).read_bytes().startswith(MAGIC)
    model.refresh_from_db()
    assert model.active_meta_id is None
    pin["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="conflicts"):
        deploy(plan, HELPER)


@pytest.mark.django_db
def test_model_catalogue(plan, package_root):
    import lx_dtypes
    from endoreg_db.models.administration.ai.ai_model import AiModel
    from endoreg_db.models.label.label_set import LabelSet

    imports, _ = package_root
    source = imports / "catalogue"
    shipped = Path(lx_dtypes.__file__).parent / "data/terminology"
    for module in (
        "endoreg_reference",
        "endoreg_information_sources",
        "lx_units",
        "information_source_data",
    ):
        shutil.copytree(shipped / module, source / module)
    digest = subprocess.check_output([HELPER, "digest", source], text=True).strip()
    plan["dtypes"].append(
        dict(
            name="endoreg_reference",
            version="2.0.0",
            source=source.name,
            sha256=digest,
            importModelCatalog=True,
        )
    )
    deploy(plan, HELPER)
    deploy(plan, HELPER)
    assert (
        AiModel.objects.filter(
            name="image_multilabel_classification_colonoscopy_default"
        ).count()
        == 1
    )
    assert (
        LabelSet.objects.filter(name="endoscopy_nice_classification", version=1).count()
        == 1
    )


def test_fleet_release_stages_then_registers_without_selection(
    package_root, vocabulary_source, tmp_path
):
    from lx_dtypes.terminology.terminology_loader import get_terminology_service
    from endoreg_db.services.studies.vocabulary import host_study_vocabulary

    base = Path(__file__).resolve().parents[2] / "packages/lux-assets"
    publish = runpy.run_path(str(base / "bridge.py"))["terminology_release"]
    directory = tmp_path / "public"
    directory.mkdir()
    raw = b"schema_version: '1.0'\ngroups:\n  gender: [{value: other, de: Weitere}]\n"
    target = vocabulary_source(raw)
    (directory / "site.yml").write_bytes(raw)
    shutil.copytree(
        Path(os.environ["LX_DTYPES_EXAMPLE"]) / "training_terminology",
        directory / "training_terminology@1.0.0",
    )
    pins = runpy.run_path(str(base / "terminology.py"))["describe"](directory, HELPER)
    service = get_terminology_service()
    request = dict(pins, store=str(directory))
    previous = package_root[1].read_bytes() if package_root[1].exists() else None
    publish(dict(request, phase="prepare"), HELPER)
    assert (
        package_root[1].read_bytes() if package_root[1].exists() else None
    ) == previous
    assert target.read_bytes() == raw
    publish(dict(request, phase="publish"), HELPER)
    assert service.active_identity() is None
    publish(dict(request, phase="verify"), HELPER)
    assert (
        service.load("training_terminology", "1.0.0").config.package_kind
        == "terminology"
    )
    assert host_study_vocabulary().label("gender", "other") == "Weitere"
