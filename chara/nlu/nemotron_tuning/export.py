import hashlib
from pathlib import Path
from brainbox.deciders import Nemotron, NemotronTraining
from brainbox.deciders.voice_analysis.nemotron.app.model import NemotronModelSpec
from chara.common import Chara
from chara.nlu.nemotron_tuning.common import run_folder


def _export(checkpoint: NemotronTraining.Checkpoint, strength: float, model: str) -> str:
    api = Chara.Apis.brainbox_api

    @Chara.phase
    def gguf():
        return api.execute(NemotronTraining.new_task().export(checkpoint, strength))

    @Chara.phase
    def installed():
        sha, size = hashlib.sha256(), 0

        def chunks():
            nonlocal size
            for chunk in api.cache.open(gguf):
                sha.update(chunk)
                size += len(chunk)
                yield chunk

        filename = f'{model}.gguf'
        api.resources(Nemotron).upload(f'models/{filename}', chunks())
        spec = NemotronModelSpec(url='', filename=filename, size=size, sha256=sha.hexdigest())
        api.execute(Nemotron.new_task().download_model(model, spec))
        return model

    print(f"Installed as {installed}: StreamingSTTService(..., nemotron_model='{installed}')")
    return installed


def export(run: str, checkpoint: str = 'best', strength: float = 1.0, model: str | None = None, folder: Path | None = None) -> str:
    """
    Merges the adapter `checkpoint` of the training `run` (see train.py) at `strength`, converts it to GGUF on NemotronTraining
    and installs it in Nemotron as `model` (<run>-<checkpoint>-<strength> if None). Returns the name of the model.
    Give each GGUF its own name, or restart Nemotron: a running decider keeps the model it has loaded under that name.
    """
    checkpoints = Chara.from_folder(run_folder(run, folder)/'training').result
    found = [c for c in checkpoints if c.name == checkpoint]
    if not found:
        raise ValueError(f"No checkpoint {checkpoint} in {run}, there are {[c.name for c in checkpoints]}")
    if model is None:
        model = f'{run}-{checkpoint}-{strength}'
    Chara.start(run_folder(run, folder)/f'export-{model}')
    return Chara.call(_export)(found[0], strength, model)


if __name__ == '__main__':
    export('run1', 'best', 0.4, 'multilingual-tuned')
