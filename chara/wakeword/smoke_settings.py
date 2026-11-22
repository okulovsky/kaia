"""Small runs matching the former smoke configuration; other values are inherited."""

from dataclasses import dataclass, field

from .settings import GenerationSettings, TrainingSettings


@dataclass
class SmokeGenerationSettings(GenerationSettings):
    positive_train: int = 2  # Two accepted wake-word recordings for training.
    positive_test: int = 2  # Two accepted wake-word recordings for validation.
    negative_train: int = 2  # Two similar-word recordings for training.
    negative_test: int = 2  # Two similar-word recordings for validation.
    batch_size: int = 2  # Small synthesis batches; eight accepted recordings in total.


@dataclass
class SmokeTrainingSettings(TrainingSettings):
    mode: str = "smoke"  # Label for a short verification run.
    stage_steps: list[int] = field(default_factory=lambda: [8, 4, 4])  # Steps in each of the three stages.
    batch_counts: dict[str, int] = field(default_factory=lambda: {
        "positive": 2, "adversarial_negative": 2, "background": 4,
    })  # Small per-class batches matching the former smoke configuration.
    accumulation_examples: int = 8  # Accumulate gradients over eight examples.
    max_negative_weight: float = 10.0  # Initial upper limit for the negative-example weight.
    minimum_positive_train: int = 2  # Accept the small dataset produced by smoke generation.
    minimum_positive_validation: int = 2  # Require two original validation recordings.
