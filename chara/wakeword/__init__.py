"""Chara orchestration for wakeword generation and remote training."""


def __getattr__(name):
    if name in ("GenerationPipeline", "WakewordPipeline", "generate_dataset", "run"):
        from .generation import pipeline

        return getattr(pipeline, name)
    if name in ("TrainingPipeline", "train_dataset"):
        from .training import client

        return getattr(client, name)
    if name in ("GenerationSettings", "TrainingSettings"):
        from . import settings
        return getattr(settings, name)
    if name == "render_training_report":
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.reporting import (
            render_training_report,
        )

        return render_training_report
    if name == "run_training":
        from .training.pipeline import run_training

        return run_training
    if name == "run_full":
        from .training.full_pipeline import run_full

        return run_full
    raise AttributeError(name)
