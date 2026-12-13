import sys
from pathlib import Path

if (
    not __package__
):  # Allow direct execution without installing the repository as a package.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from chara.wakeword.audio_generation import generate_audio_dataset
from chara.wakeword.settings import AudioGenerationSettings

MODEL_NAME = "computer_v1"
WAKEWORDS = ["computer"]

if __name__ == "__main__":
    manifest = generate_audio_dataset(
        model_name=MODEL_NAME,
        positive_phrases=WAKEWORDS,
        positive_count=4000,
        negative_count=1500,
        custom_negative_phrases=["commuter"],
        settings=AudioGenerationSettings(),
    )
    print(f"Wakeword recordings: {manifest}")
