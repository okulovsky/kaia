"""Generation transport settings are shared with the decider without importing ML libraries."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.settings")
