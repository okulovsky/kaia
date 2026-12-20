"""Log live BrainBox readiness before starting wakeword work."""

import yaml

from chara import Chara, logger

from ..generation.environment import requirements


def check_readiness(stage):
    api = Chara.Apis.brainbox_api
    try:
        statuses = {
            status.name: status for status in api.controllers.status().controllers
        }
    except Exception as error:
        logger.info(f"BLOCKED  BrainBox connection: {error}")
        raise RuntimeError(
            "BrainBox is unavailable; start or connect to the server"
        ) from error

    checks = []
    names = (
        ("WakewordTraining", "ParlerTts", "Vosk")
        if stage == "generation"
        else ("WakewordTraining",)
    )
    models = requirements() if stage == "generation" else {}
    for name in names:
        status = statuses.get(name)
        installed = bool(status and status.installed)
        checks.append(
            (
                name + "/image",
                installed,
                "installed" if installed else "not registered or image missing",
            )
        )
        if not installed:
            continue
        storage = api.resources(name)
        if name in models:
            model, expected = models[name]
            has_manifest = storage.is_file("installation.yaml")
            manifest = (
                (yaml.safe_load(storage.read("installation.yaml")) or {})
                if has_manifest
                else {}
            )
            checks.append(
                (
                    f"{name}/{model}",
                    manifest.get(model) == expected,
                    "model installation",
                )
            )
        else:
            checks.append(
                (
                    "WakewordTraining/generation",
                    storage.is_file("generation/manifest.json"),
                    "generation resources",
                )
            )
            if stage == "training":
                checks.append(
                    (
                        "WakewordTraining/background",
                        storage.is_file("background/manifest.json"),
                        "ACAV resources",
                    )
                )

    for name, available, detail in checks:
        logger.info(f"{'READY' if available else 'MISSING':8} {name:36} {detail}")
    if not all(available for _, available, _ in checks):
        raise RuntimeError(
            "Wakeword prerequisites are missing; prepare the listed BrainBox deciders and resources"
        )
