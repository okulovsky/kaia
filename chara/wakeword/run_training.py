import sys
from pathlib import Path

if not __package__:  # Allow direct execution without installing the repository as a package.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from chara.wakeword.scripts import train_wakeword
from chara.wakeword.settings import TrainingSettings
from chara import Chara

MODEL_NAME = "computer_v1"  # Links generation and training; use the same name in both launchers.
# Override this path to train on another compatible local dataset.
DATASET = Chara.Apis.content_folder / "wakeword" / MODEL_NAME / "generation" / "portable-dataset"

if __name__ == "__main__":
    train_wakeword(MODEL_NAME, TrainingSettings(), dataset=DATASET)
