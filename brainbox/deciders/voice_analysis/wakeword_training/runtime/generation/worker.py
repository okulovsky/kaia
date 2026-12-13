"""Generation endpoints use the same container and resource volume as training."""

import re
import tempfile
from pathlib import Path

from foundation_kaia.marshalling import FileLikeHandler

from ..archives import BUDGET, extract_archive, write_archive
from ..io import read_json, sha256, write_json
from ..manifests import PARTS, identity
from .resources import ResourceInstaller, default_specs
from .settings import GenerationSettings


class GenerationWorker:
    def __init__(self, resources_folder):
        self.root = Path(resources_folder) / "generation"

    def resources(self, parameters, prepare=False):
        if prepare:
            from .dependencies import issues
            errors = issues()
            if errors:
                raise RuntimeError("WakewordTraining image dependencies: " + "; ".join(errors))
        settings = GenerationSettings(**parameters).validate()
        installer = ResourceInstaller(self.root)
        specs = settings.resource_specs or default_specs()
        if prepare:
            requested = self.root / "requested.json"
            reusable = (self.root / "manifest.json").is_file() and requested.is_file() and read_json(requested) == specs
            result = installer.load(specs) if reusable else installer.prepare(specs)
        else:
            # Preparation verifies all hashes once; individual tasks check paths and versions.
            result = installer.load(specs, verify=False)
        result["backend"] = "brainbox-parler-v1"
        result["generation_source_id"] = identity({
            path.name: sha256(path) for path in sorted(Path(__file__).parent.glob("*.py"))
        })
        return result

    def _settings_and_resources(self, parameters, expected):
        settings = GenerationSettings(**parameters).validate()
        current = self.resources(parameters)
        if any(expected.get(key) != value for key, value in current.items()):
            raise ValueError("generation resources changed; use a new MODEL_NAME")
        settings.resource_folder = str(self.root)
        return settings, current

    def negative_texts(self, parameters, resources, count):
        from .texts import generate_negative_texts

        if type(count) is not int or count <= 0:
            raise ValueError("negative text count must be a positive integer")
        settings, current = self._settings_and_resources(parameters, resources)
        return generate_negative_texts(settings, current, count)

    def negative_candidates(self, target_phrases, custom_negative_phrases=None):
        from .texts import negative_candidates

        return negative_candidates(target_phrases, custom_negative_phrases)

    def normalize(self, samples, audio):
        from .normalization import normalize

        names = []
        for sample in samples:
            sample_id = sample["sample_id"]
            if not isinstance(sample_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", sample_id):
                raise ValueError("unsafe sample id")
            names.append(sample_id + ".wav")
        if not names or len(names) != len(set(names)):
            raise ValueError("empty or duplicate samples")
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=work)
        try:
            folder = Path(temporary.name)
            incoming = folder / "audio.zip"
            size = 0
            with incoming.open("wb") as output:
                for chunk in FileLikeHandler.to_bytes_iterable(audio):
                    size += len(chunk)
                    if size > BUDGET:
                        raise ValueError("audio upload exceeds budget")
                    output.write(chunk)
            source = extract_archive(incoming, folder / "audio", names)
            destination = folder / "normalized"
            destination.mkdir()
            files = {}
            report = []
            for sample, name in zip(samples, names):
                try:
                    files[name] = normalize(source / name, destination / name)
                    report.append({"sample_id": sample["sample_id"], "error": None})
                except (ValueError, RuntimeError, OSError) as error:
                    report.append({"sample_id": sample["sample_id"], "error": str(error)})
            write_json(folder / "normalization.json", report)
            files["normalization.json"] = folder / "normalization.json"
            archive = write_archive(folder / "normalized.zip", files)
        except Exception:
            temporary.cleanup()
            raise
        return self._stream_archive(archive, temporary)

    def augment(self, parameters, samples, audio):
        from .augmentation import augment

        return augment(self.root, parameters, samples, audio)

    def augmentation_resources(self):
        from .augmentation import describe_resources

        return describe_resources(self.root)

    def feature_extractor(self):
        from .prepared_features import describe_extractor

        return describe_extractor(self.root.parent)

    def extract_prepared_features(self, request, audio):
        from .prepared_features import extract_prepared_features

        return extract_prepared_features(self.root.parent, request, audio)

    def features(self, parameters, resources, samples, audio):
        from collections import Counter

        from .features import compute

        settings, current = self._settings_and_resources(parameters, resources)
        names = []
        counts = Counter()
        for sample in samples:
            sample_id = sample["sample_id"]
            if not isinstance(sample_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", sample_id):
                raise ValueError("unsafe sample id")
            name = sample_id + ".wav"
            if sample["file"] != name:
                raise ValueError("audio filename does not match sample id")
            names.append(name)
            counts[sample["class_label"] + "_" + sample["split"]] += 1
        if len(names) != len(set(names)) or dict(counts) != settings.counts:
            raise ValueError("duplicate samples or unexpected source counts")
        work = self.root / "work"
        work.mkdir(parents=True, exist_ok=True)
        # Compute in the endpoint's worker thread, then stream only the finished archive.
        temporary = tempfile.TemporaryDirectory(dir=work)
        try:
            folder = Path(temporary.name)
            incoming = folder / "audio.zip"
            size = 0
            with incoming.open("wb") as output:
                for chunk in FileLikeHandler.to_bytes_iterable(audio):
                    size += len(chunk)
                    if size > BUDGET:
                        raise ValueError("audio upload exceeds budget")
                    output.write(chunk)
            source = extract_archive(incoming, folder / "audio", names)
            files = compute(
                source, folder / "features", {"samples": samples},
                settings.canonical(), ResourceInstaller(self.root).paths(current),
            )
            if set(files) != {name + ".npy" for name in PARTS}:
                raise ValueError("incomplete feature result")
            archive = write_archive(folder / "features.zip", files)
        except Exception:
            temporary.cleanup()
            raise
        return self._stream_archive(archive, temporary)

    @staticmethod
    def _stream_archive(archive, temporary):
        try:
            yield from FileLikeHandler.to_bytes_iterable(archive)
        finally:
            temporary.cleanup()
