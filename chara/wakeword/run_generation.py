import sys
from pathlib import Path

if not __package__:  # Allow direct execution without installing the repository as a package.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from chara.wakeword.scripts import generate_wakeword
from chara.wakeword.settings import GenerationSettings

MODEL_NAME = "computer_v1"  # Links generation and training; use the same name in both launchers.
WAKEWORDS = ["computer"]  # Wake-word pronunciation variants; multiple words or multiword phrases are allowed.

if __name__ == "__main__":
    generate_wakeword(MODEL_NAME, WAKEWORDS, GenerationSettings())
