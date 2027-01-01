from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.dto import (
    TrainingResult,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.prepared_features import (
    feature_rows,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import (
    read_json,
    write_json,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.locking import run_lock
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import (
    identity,
    normalized,
    validate_dataset,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.portable_results import (
    verify_result,
)
from chara import Chara, brainbox_training_pipeline

from ..dataset_preparation.pipeline import validate_dataset as validate_prepared_wavs
from ..common.readiness import check_readiness
from ..settings import TrainingSettings
from .prepared_features import portable_folder, prepare_features, receive_file
from .results import unpack_result


@dataclass(frozen=True)
class _TrainingPlan:
    source: Path
    feature_cache: Path
    output: Path
    prepared: dict
    parameters: dict
    expected: dict


def train_wakeword(
    model_name,
    target_variants,
    dataset=None,
    settings=None,
    *,
    run_dir=None,
    feature_batch_size=16,
):
    """Train and export a wakeword model from a prepared WAV dataset."""
    plan = _prepare_training(model_name, target_variants, dataset, settings, run_dir)
    Chara.start(plan.output.parent / "readiness" / uuid4().hex)
    Chara.call(check_readiness, "readiness")("training")
    archive, inputs = _prepare_training_features(plan, model_name, feature_batch_size)
    if plan.parameters["optuna_timeout_hours"]:
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.settings import (
            TrainingSettings as PipelineSettings,
        )
        from .client import train_dataset

        return train_dataset(
            portable_folder(archive),
            PipelineSettings(**plan.parameters),
            inputs["expected_dataset"],
            plan.output,
        )

    def run_pipeline():
        task = _training_task(training_id, archive, inputs)
        reference = Chara.call(brainbox_training_pipeline, "training")(task)
        Chara.call(_export, "export")(plan.output, reference, model_name)
        return reference

    with run_lock(plan.output):
        training_id = _bind_training(plan.output, inputs)
        Chara.start(plan.output / "orchestration")
        reference = Chara.call(run_pipeline, "train_and_export")()
        return _verify_training(plan.output, model_name, inputs, reference, training_id)


def _prepare_training(model_name, target_variants, dataset, settings, run_dir):
    settings = settings if settings is not None else TrainingSettings()
    parameters = settings.build(model_name).canonical()
    model_folder = Chara.Apis.content_folder / "wakeword" / model_name
    source = Path(
        dataset if dataset is not None else model_folder / "prepared-dataset"
    ).resolve()
    prepared, expected = _inspect_wavs(source, model_name, target_variants, settings)
    output = Path(
        run_dir if run_dir is not None else model_folder / "training-runs" / uuid4().hex
    ).resolve()
    return _TrainingPlan(
        source, model_folder / "feature-cache", output, prepared, parameters, expected
    )


def _prepare_training_features(plan, model_name, feature_batch_size):
    extractor = _check_extractor(plan.expected["resource_profile"])
    request = _feature_request(
        plan.prepared,
        model_name,
        plan.expected["target_variants"],
        extractor,
        feature_batch_size,
    )
    feature_id, archive = prepare_features(
        plan.feature_cache, plan.source, plan.prepared, request
    )
    manifest = validate_dataset(portable_folder(archive), plan.expected)
    return archive, {
        "dataset_id": plan.prepared["dataset_id"],
        "feature_request_id": feature_id,
        "extractor": extractor,
        "parameters": plan.parameters,
        "expected_dataset": {
            **plan.expected,
            "corpus_id": manifest["corpus_id"],
            "background_identity": identity(extractor["background"]),
        },
    }


def _training_task(training_id, archive, inputs):
    # A remote BrainBox can instead receive a cache name from api.cache.upload().
    return WakewordTraining.new_task().train(
        training_id, inputs["parameters"], inputs["expected_dataset"], dataset=archive
    )


def _inspect_wavs(source, model_name, target_variants, settings):
    variants = normalized(target_variants)
    prepared = validate_prepared_wavs(source)
    if (
        prepared.get("schema_version"),
        prepared.get("sample_rate"),
        prepared.get("window_samples"),
    ) != (1, 16000, 32000):
        raise ValueError("Unsupported prepared WAV manifest")
    if prepared["model_name"] != model_name:
        raise ValueError("Prepared dataset model name mismatch")
    if (
        prepared.get("positive_phrases") is not None
        and normalized(prepared["positive_phrases"]) != variants
    ):
        raise ValueError("Prepared dataset wake word variants mismatch")
    minimums = {
        "train": settings.minimum_positive_train,
        "validation": settings.minimum_positive_validation,
    }
    for role, split in (("train", "train"), ("validation", "test")):
        count = sum(
            s["class_label"] == "positive" and s["split"] == split
            for s in prepared["samples"]
        )
        if count < minimums[role]:
            raise ValueError(
                f"positive/{split}: {count} available, minimum {minimums[role]}"
            )
    return prepared, {
        "target_variants": target_variants,
        "minimum_positive_counts": minimums,
        "resource_profile": settings.server_resource_profile,
    }


def _check_extractor(profile_id):
    extractor = Chara.Apis.brainbox_api.execute(
        WakewordTraining.new_task().feature_extractor()
    )
    background = extractor["background"]
    if (
        background["profile_id"] != profile_id
        or background["feature_space"] != extractor["feature_space"]
    ):
        raise ValueError(
            "Installed extractor and requested ACAV profile are incompatible"
        )
    return extractor


def _feature_request(prepared, model_name, target_variants, extractor, batch_size):
    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise ValueError("Feature batch size must be between 1 and 256")
    return {
        "dataset_id": prepared["dataset_id"],
        "batch_size": batch_size,
        "target": {"name": model_name, "variants": target_variants},
        "extractor": extractor,
        "rows": feature_rows(prepared["samples"]),
    }


def _bind_training(root, inputs):
    path = root / "training-input.json"
    if path.exists():
        record = read_json(path)
        if record["inputs"] != inputs:
            raise ValueError("Training request changed; choose another run directory")
        return record["training_id"]
    if any(item.name != ".wakeword.lock" for item in root.iterdir()):
        raise ValueError("Training output is not empty; choose another run directory")
    training_id = uuid4().hex
    write_json(path, {"training_id": training_id, "inputs": inputs})
    return training_id


def _export(root, reference, model_name):
    archive = receive_file(WakewordTraining.new_task().export(reference))
    return unpack_result(archive, root, reference, model_name)


def _verify_training(root, model_name, inputs, reference, training_id):
    result = verify_result(root, reference)
    snapshot = read_json(root / "data-snapshot.json")["generation_settings"]
    if (
        result["training_id"] != training_id
        or snapshot.get("portable_corpus_id") != inputs["expected_dataset"]["corpus_id"]
        or snapshot.get("feature_request_id") != inputs["feature_request_id"]
    ):
        raise ValueError("Training result belongs to a different request")
    return TrainingResult(
        "complete",
        root,
        root / (model_name + ".onnx"),
        root / "report.html",
        root / "metrics.json",
        report_ru=root / "report_ru.html",
        history=root / "history.jsonl",
        scores=root / "scores",
        manifest=root / "result-manifest.json",
        remote_reference=reference,
    )
