"""Settings for independent generation and training; launchers define model names and wake words."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AudioGenerationSettings:
    language_code: str = "en"
    prefix: str = "Hi "
    suffix: str = " go."
    model: str = "mini-v1"
    seed: int = 42
    voices_per_batch: int = 4
    options_per_voice: int = 4
    batch_size: int = 100
    max_iterations: int = 10_000
    reporting: bool = False


@dataclass(frozen=True)
class DatasetPreparationSettings:
    seed: int = 42
    validation_fraction: float = 0.25
    minimum_positive_train: int = 2000
    minimum_positive_validation: int = 500
    augmentation_batch_size: int = 16
    processing_batch_size: int = 64

    def validate(self):
        sizes = (
            self.minimum_positive_train,
            self.minimum_positive_validation,
            self.augmentation_batch_size,
            self.processing_batch_size,
        )
        if any(type(size) is not int or size < 1 for size in sizes):
            raise ValueError("Minimum counts and batch size must be positive integers")
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError("seed must be an unsigned 32-bit integer")
        if not 0 < self.validation_fraction < 1:
            raise ValueError("validation_fraction must be between zero and one")


@dataclass
class GenerationSettings:
    language_code: str = "en"  # The similar-word generator currently supports English only.
    positive_train: int = 3000  # Accepted original wake-word recordings for training.
    positive_test: int = 1000  # Accepted original wake-word recordings for validation.
    negative_train: int = 2000  # Similar-word recordings for training.
    negative_test: int = 500  # Similar-word recordings for validation.
    seed: int = 42  # Random seed for texts, voices and augmentation.
    batch_size: int = 50  # Recordings planned in each synthesis batch.
    min_vosk_confidence: float = 0.7  # Minimum Vosk confidence for accepting a wake word.
    prefix: str = "Hi "  # Text before the wake word; cropped after recognition.
    suffix: str = " go."  # Text after the wake word; cropped after recognition.
    augmentation_rounds: int = 1  # Augmentation passes over the original recordings.
    augmentation_batch_size: int = 16  # Audio batch size for augmentation and feature extraction in the worker.
    custom_negative_phrases: list[str] = field(default_factory=list)  # Additional negative phrases.

    def build(self, model_name, wakewords):
        from .generation.settings import GenerationSettings as PipelineSettings

        return PipelineSettings(
            name=model_name,
            target_variants=list(wakewords),
            resource_specs=[],  # The WakewordTraining image defines model and corpus versions.
            language_code=self.language_code,
            counts={
                "positive_train": self.positive_train,
                "positive_test": self.positive_test,
                "negative_train": self.negative_train,
                "negative_test": self.negative_test,
            },
            seed=self.seed,
            batch_size=self.batch_size,
            min_vosk_confidence=self.min_vosk_confidence,
            prefix=self.prefix,
            suffix=self.suffix,
            augmentation_rounds=self.augmentation_rounds,
            augmentation_batch_size=self.augmentation_batch_size,
            custom_negative_phrases=list(self.custom_negative_phrases),
            processing_backend="brainbox-v1",
            resource_folder="/resources/generation",
        ).validate()


@dataclass
class TrainingSettings:
    optuna_timeout_hours: float = 24.0  # Total search budget in hours. Zero disables tuning.
    mode: str = "production"  # Run label; stage_steps controls training duration.
    seed: int = 42  # Random seed for training.
    device: str = "auto"  # cpu, cuda or auto; resolved inside the worker.
    num_threads: int = 2  # PyTorch CPU threads inside the container.
    stage_steps: list[int] = field(default_factory=lambda: [20000, 2000, 2000])  # Steps in each of the three stages.
    stage_learning_rates: list[float] = field(default_factory=lambda: [1e-4, 1e-5, 1e-6])  # Learning rate for each stage.
    batch_counts: dict[str, int] = field(default_factory=lambda: {
        "positive": 32, "adversarial_negative": 32, "background": 64,
    })  # Examples of each class per batch.
    accumulation_examples: int = 128  # Examples accumulated per weight update.
    max_negative_weight: float = 1500  # Initial upper limit for the negative-example weight.
    target_window_fp_per_hour: float = 0.5  # Target false positive background windows per hour.
    threshold: float = 0.5  # Model score threshold used for validation.
    validations_per_stage: int = 20  # Validation checks per stage, up to 20.
    validation_start_fractions: list[float] = field(default_factory=lambda: [0.75, 0.0, 0.0])  # Fraction of each stage completed before validation starts.
    validation_batch_size: int = 4096  # Batch size used for validation.
    minimum_positive_train: int = 2000  # Minimum original positive recordings in the training dataset.
    minimum_positive_validation: int = 1000  # Minimum original positive recordings for validation.
    export_atol: float = 1e-5  # Absolute tolerance when comparing PyTorch and ONNX outputs.
    export_rtol: float = 1e-4  # Relative tolerance when comparing PyTorch and ONNX outputs.
    server_resource_profile: str = "acav-notebook-v1"  # Required version of the server background corpus.

    def build(self, model_name):
        from dataclasses import asdict
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.settings import (
            TrainingSettings as PipelineSettings,
        )

        for value in (self.minimum_positive_train, self.minimum_positive_validation):
            if type(value) is not int or value <= 0:
                raise ValueError("minimum positive counts must be positive integers")
        values = asdict(self)
        for key in ("minimum_positive_train", "minimum_positive_validation", "server_resource_profile"):
            values.pop(key)
        return PipelineSettings(model_name=model_name, **values).validate()
