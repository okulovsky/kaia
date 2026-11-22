"""Compatibility import; the implementation belongs to the server generation workflow."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.verification")
