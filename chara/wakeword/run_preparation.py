import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from chara.wakeword.dataset_preparation import prepare_wakeword_dataset
from chara.wakeword.settings import DatasetPreparationSettings

MODEL_NAME = "computer_v1"

if __name__ == "__main__":
    result = prepare_wakeword_dataset(
        model_name=MODEL_NAME,
        settings=DatasetPreparationSettings(),
    )
    print(f"Prepared WAV dataset: {result}")
