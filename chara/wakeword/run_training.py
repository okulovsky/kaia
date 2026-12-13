import sys
from pathlib import Path

if (
    not __package__
):  # Allow direct execution without installing the repository as a package.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from chara.wakeword.settings import TrainingSettings
from chara.wakeword.training.wav_pipeline import train_wakeword

MODEL_NAME = "computer_v1"
WAKEWORDS = ["computer"]

if __name__ == "__main__":
    result = train_wakeword(
        MODEL_NAME,
        WAKEWORDS,
        settings=TrainingSettings(),
    )
    print(f"Wakeword model: {result.model}")
    print(f"Wakeword report: {result.report}")
