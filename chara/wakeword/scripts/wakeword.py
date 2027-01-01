"""Independent generation and training with local portable feature datasets."""

import re

from ..audio_generation import generate_audio_dataset as generate_wakeword
from ..settings import TrainingSettings

__all__ = ["generate_wakeword", "train_wakeword"]


def _model_folder(model_name):
    from chara import Chara

    if not isinstance(model_name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", model_name):
        raise ValueError("MODEL_NAME must be lowercase snake_case")
    reserved = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
    if model_name.upper() in reserved:
        raise ValueError("MODEL_NAME must not be a reserved Windows filename")
    return Chara.Apis.content_folder / "wakeword" / model_name


def train_wakeword(model_name, settings=None, *, dataset=None):
    from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import (
        validate_dataset,
    )
    from chara import Chara

    from ..generation.io import read_json
    from ..generation.packaging import resolve_dataset
    from ..training.client import train_dataset
    from .prepare import prepare_training

    root = _model_folder(model_name)
    settings = settings if settings is not None else TrainingSettings()
    parameters = settings.build(model_name)
    source = resolve_dataset(dataset if dataset is not None else root / "generation/portable-dataset")
    manifest = read_json(source / "manifest.json")
    requirements = {
        "target_variants": manifest["target"]["variants"],
        "minimum_positive_counts": {
            "train": settings.minimum_positive_train,
            "validation": settings.minimum_positive_validation,
        },
        "resource_profile": settings.server_resource_profile,
    }
    validate_dataset(source, requirements)
    api = Chara.Apis.brainbox_api
    api.wait_for_connection(30)
    status = prepare_training(api)
    if not status["ready"]:
        raise RuntimeError(f"Wakeword training resources are not ready: {status}")
    result = train_dataset(source, parameters, requirements, root / "training")
    print(f"Wakeword model: {result.model}")
    print(f"Wakeword report: {result.report}")
    return result
