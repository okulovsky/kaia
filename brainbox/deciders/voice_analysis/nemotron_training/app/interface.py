from foundation_kaia.marshalling import service, FileLike
from foundation_kaia.brainbox_utils import BrainboxReportItem, brainbox_websocket, brainbox_endpoint
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class NemotronCheckpoint:
    training_id: str
    # 'best' for the adapter with the lowest dev WER, 'step-NNNNNN' for the intermediate ones
    name: str
    step: int
    dev_wer: float


@dataclass
class NemotronTrainingParameters:
    """
    train, dev, replay: the manifests inside the dataset archive, paths relative to its root.
    A manifest is a JSON line per utterance: {"audio": "wavs/x.wav", "text": "Позвони Сакуре.", "language": "ru-RU"},
    the audio path relative to the manifest. See chara/nlu/nemotron_tuning/README.md for the meaning of the settings.

    keep_intermediate keeps the adapter of each evaluation (every eval_every steps), not only the best one.
    """
    train: list[str]
    dev: list[str]
    replay: list[str] = field(default_factory=list)
    replay_share: float = 0.5
    replay_batch: int | None = None
    steps: int = 3000
    batch: int = 16
    lr: float = 1e-4
    warmup: int = 200
    rank: int = 16
    targets: str = 'all'
    max_loss_per_token: float = 20.0
    augment: float = 0.5
    noise_dir: str | None = None
    snr_min: float = 5
    snr_max: float = 30
    eval_every: int = 250
    dev_limit: int = 300
    keep_intermediate: bool = False
    seed: int = 0


@service
class NemotronTrainingInterface:
    @brainbox_websocket
    def train(self, training_id: str, parameters: NemotronTrainingParameters, dataset: Iterable[bytes] | FileLike) -> Iterable[BrainboxReportItem[list[NemotronCheckpoint]]]:
        """Trains a LoRA adapter of Nemotron on a zip with manifests and audio, streaming the progress, the losses and the dev WER."""
        ...

    @brainbox_endpoint
    def export(self, checkpoint: NemotronCheckpoint, strength: float = 1.0, outtype: str = 'q8_0') -> FileLike:
        """Merges the adapter at the strength and converts the model to the GGUF of the Nemotron decider."""
        ...

    @brainbox_endpoint
    def delete(self, training_id: str) -> None:
        """Deletes all data associated with a training session."""
        ...
