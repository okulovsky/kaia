import json
import os
import zipfile
from pathlib import Path
from chara.common import Chara


def default_folder() -> Path:
    """
    $datasets/: the manifests and their audio, the paths of the manifests in the scripts are relative to it;
    $runs/<run>/: the trainings, their exports and the comparisons, Chara caches
    """
    return Chara.Apis.content_folder/'nlu'/'nemotron-tuning'


def data_folder(folder: Path | None = None) -> Path:
    return (folder or default_folder())/'$datasets'


def run_folder(run: str, folder: Path | None = None) -> Path:
    return (folder or default_folder())/'$runs'/run


def zip_manifests(data: Path, manifests: list[str], extra_folders: list[str], path: Path) -> Path:
    """The manifests, the audio they reference and the files of `extra_folders`, at their paths relative to `data`"""
    names = set()
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_STORED) as file:
        def add(source: Path):
            name = Path(os.path.normpath(source)).relative_to(data).as_posix()
            if name not in names:
                names.add(name)
                file.write(source, name)

        for manifest in manifests:
            manifest_path = data/manifest
            add(manifest_path)
            for line in manifest_path.read_text().splitlines():
                if line.strip():
                    add(manifest_path.parent/json.loads(line)['audio'])
        for folder in extra_folders:
            files = sorted(f for f in (data/folder).rglob('*') if f.is_file())
            # train_lora.py reads the .wav files of noise_dir and makes white noise without them, so a wrong folder is an error
            if not any(f.suffix == '.wav' for f in files):
                raise ValueError(f'No .wav files in {data/folder}')
            for source in files:
                add(source)
    return path
