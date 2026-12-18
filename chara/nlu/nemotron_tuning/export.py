import hashlib
import json
from pathlib import Path
from brainbox.deciders import Nemotron, NemotronTraining
from brainbox.deciders.voice_analysis.nemotron.app.model import NemotronModelSpec
from chara.common import Chara
from chara.nlu.nemotron_tuning import compare
from chara.nlu.nemotron_tuning.common import run_folder


def check_arguments(path: Path, arguments: dict):
    """
    The export of a model is cached by the name of the model: another checkpoint or strength under the same name would
    return the old model. So the arguments of the first export are kept in `path`, and other ones are an error.
    """
    if path.is_file():
        made = json.loads(path.read_text())
        if made != arguments:
            raise ValueError(f'The model of {path.stem} was made with {made}, not {arguments}: '
                             f'give the model another name, or delete {path} and {path.with_suffix("")} to replace it')
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(arguments))


def _export(checkpoint: NemotronTraining.Checkpoint, strength: float, model: str, folder: Path | None) -> str:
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
        # The GGUF is in Nemotron now, the copy in the cache of BrainBox is 0.8 GB more on the disk
        api.cache.delete(gguf)
        compare.forget(model, folder)
        return model

    print(f"Installed as {installed}: StreamingSTTService(..., nemotron_model='{installed}')")
    return installed


def export(run: str, checkpoint: str = 'best', strength: float = 1.0, model: str | None = None, folder: Path | None = None) -> str:
    """
    Merges the adapter `checkpoint` of the training `run` (see train.py) at `strength`, converts it to GGUF on NemotronTraining
    and installs it in Nemotron as `model` (<run>-<checkpoint>-<strength> if None). Returns the name of the model.
    The export is cached in $runs/<run>/export-<model>, with its arguments in export-<model>.json: the same name with another
    checkpoint or strength is an error. The GGUF also stays in the training folder of NemotronTraining until
    NemotronTraining.new_task().delete(run).
    Give each GGUF its own name, or restart Nemotron: a running decider keeps the model it has loaded under that name.
    """
    checkpoints = Chara.from_folder(run_folder(run, folder)/'training').result
    found = [c for c in checkpoints if c.name == checkpoint]
    if not found:
        raise ValueError(f"No checkpoint {checkpoint} in {run}, there are {[c.name for c in checkpoints]}")
    if model is None:
        model = f'{run}-{checkpoint}-{strength}'
    arguments = dict(training_id=found[0].training_id, checkpoint=checkpoint, step=found[0].step, strength=strength)
    check_arguments(run_folder(run, folder)/f'export-{model}.json', arguments)
    Chara.start(run_folder(run, folder)/f'export-{model}')
    return Chara.call(_export)(found[0], strength, model, folder)


if __name__ == '__main__':
    export('run1', 'best', 0.4, 'multilingual-tuned')
    # The base converted the same way, to compare with
    export('run1', 'best', 0.0, 'run1-base')
