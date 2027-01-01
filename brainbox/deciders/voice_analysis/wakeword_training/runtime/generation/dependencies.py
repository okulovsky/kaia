"""Checks run inside the decider; they never install packages into the host."""

import importlib
import importlib.metadata
import json
import shutil


PACKAGES = {
    "numpy": "1.26.4", "scipy": "1.12.0", "soundfile": "0.12.1",
    "onnxruntime": "1.17.3", "torch": "2.2.2+cpu", "torchaudio": "2.2.2+cpu",
    "audiomentations": "0.33.0", "torch-audiomentations": "0.11.1",
    "speechbrain": "0.5.16", "datasets": "2.19.2", "deep-phonemizer": "0.0.19",
    "phonemenal": "0.2.0",
}


def issues():
    errors = []
    for name, expected in PACKAGES.items():
        try:
            actual = importlib.metadata.version(name)
            if actual != expected:
                errors.append(f"{name}: expected {expected}, installed {actual}")
        except importlib.metadata.PackageNotFoundError:
            errors.append(f"{name}: not installed in WakewordTraining")
    for module in ("openwakeword.data", "dp.phonemizer", "speechbrain", "pronouncing"):
        try:
            importlib.import_module(module)
        except Exception as error:
            errors.append(f"{module}: {error}")
    try:
        info = json.loads(importlib.metadata.distribution("openwakeword").read_text("direct_url.json") or "{}")
        if info.get("vcs_info", {}).get("commit_id") != "368c03716d1e92591906a84949bc477f3a834455":
            errors.append("openwakeword: incompatible source revision")
    except importlib.metadata.PackageNotFoundError:
        errors.append("openwakeword: not installed in WakewordTraining")
    if not shutil.which("ffmpeg"):
        errors.append("ffmpeg: missing from the WakewordTraining image")
    try:
        from nltk.data import find

        find("corpora/cmudict")
    except (ImportError, LookupError):
        errors.append("CMUdict: missing from the WakewordTraining image")
    return errors
