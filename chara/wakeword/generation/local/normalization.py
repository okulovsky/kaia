"""Compatibility import; generation processing lives in WakewordTraining."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.normalization")
