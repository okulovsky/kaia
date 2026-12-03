"""
Installs a GGUF of export_gguf.py as a model of the Nemotron decider, through the research BrainBox. The file goes to the
models folder of the decider as <name>.gguf, and the decider checks its size and sha256 and adds it to its installation.yaml.

    python chara/nlu/nemotron_tuning/install_gguf.py --gguf <run>/nemotron-tuned.q8_0.gguf --name multilingual-tuned
"""
import argparse
import hashlib
from pathlib import Path
from brainbox.deciders import Nemotron
from brainbox.deciders.voice_analysis.nemotron.app.model import NemotronModelSpec
from chara.common import Chara


def install_gguf(gguf: Path, name: str):
    sha = hashlib.sha256()
    with open(gguf, 'rb') as file:
        while chunk := file.read(1 << 24):
            sha.update(chunk)
    api = Chara.Apis.brainbox_api
    # The file is named after the model: the GGUFs of export_gguf.py often share a file name
    filename = f'{name}.gguf'
    api.resources(Nemotron).upload(f'models/{filename}', gguf)
    spec = NemotronModelSpec(url='', filename=filename, size=gguf.stat().st_size, sha256=sha.hexdigest())
    api.execute(Nemotron.new_task().download_model(name, spec))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--gguf', required=True)
    parser.add_argument('--name', required=True, help='the model name for StreamingSTTService(nemotron_model=...)')
    args = parser.parse_args()
    install_gguf(Path(args.gguf), args.name)
    print(f'{args.gguf} is installed as {args.name}')
