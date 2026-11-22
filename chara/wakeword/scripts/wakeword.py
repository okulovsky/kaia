"""Independent generation and training with local portable feature datasets."""

import re

from ..settings import GenerationSettings, TrainingSettings


def _model_folder(model_name):
    from chara import Chara

    if not isinstance(model_name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", model_name):
        raise ValueError("MODEL_NAME must be lowercase snake_case")
    reserved = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
    if model_name.upper() in reserved:
        raise ValueError("MODEL_NAME must not be a reserved Windows filename")
    return Chara.Apis.content_folder / "wakeword" / model_name


def generate_wakeword(model_name, wakewords, settings=None):
    from chara import Chara
    from .prepare import prepare_generation
    from ..generation.pipeline import generate_dataset

    folder = _model_folder(model_name) / "generation"
    if not isinstance(wakewords, list):
        raise ValueError("WAKEWORDS must be a nonempty list of strings")
    parameters = (settings if settings is not None else GenerationSettings()).build(model_name, wakewords)
    api = Chara.Apis.brainbox_api
    api.wait_for_connection(30)
    status = prepare_generation(api, settings=parameters)
    if not status["ready"]:
        raise RuntimeError("Wakeword generation resources are not ready")
    result = generate_dataset(parameters, folder)
    print(f"Wakeword dataset: {folder}")
    return result


def train_wakeword(model_name, settings=None, *, dataset=None):
    from chara import Chara
    from .prepare import prepare_training
    from ..generation.io import read_json
    from ..generation.packaging import resolve_dataset
    from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import validate_dataset
    from ..training.client import train_dataset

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
