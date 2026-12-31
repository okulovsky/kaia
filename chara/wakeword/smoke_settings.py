"""Settings for a short run of the WAV pipelines."""

from dataclasses import dataclass, field

from .audio_generation import AudioGenerationSettings
from .dataset_preparation import DatasetPreparationSettings
from .settings import TrainingSettings

SMOKE_MODEL_NAME = "computer_smoke"


@dataclass(frozen=True)
class SmokeGenerationSettings(AudioGenerationSettings):
    voices_per_batch: int = 2
    options_per_voice: int = 2
    max_iterations: int = 8
    reporting: bool = True


@dataclass(frozen=True)
class SmokeDatasetPreparationSettings(DatasetPreparationSettings):
    minimum_positive_train: int = 2
    minimum_positive_validation: int = 1
    processing_batch_size: int = 4


@dataclass
class SmokeTrainingSettings(TrainingSettings):
    optuna_timeout_hours: float = 0.0
    mode: str = "smoke"  # Label for a short verification run.
    stage_steps: list[int] = field(default_factory=lambda: [8, 4, 4])  # Steps in each of the three stages.
    batch_counts: dict[str, int] = field(default_factory=lambda: {
        "positive": 2, "adversarial_negative": 2, "background": 4,
    })  # Small per-class batches matching the former smoke configuration.
    accumulation_examples: int = 8  # Accumulate gradients over eight examples.
    max_negative_weight: float = 10.0  # Initial upper limit for the negative-example weight.
    minimum_positive_train: int = 2  # Accept the small dataset produced by smoke generation.
    minimum_positive_validation: int = 1  # Match the smoke preparation minimum.
