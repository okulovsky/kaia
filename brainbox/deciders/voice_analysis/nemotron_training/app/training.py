import json
import os
import shutil
import zipfile
from pathlib import Path
from foundation_kaia.brainbox_utils import LongBrainboxProcess, logger, subprocess_streaming_call
from interface import NemotronTrainingParameters, NemotronCheckpoint

APP_FOLDER = Path(__file__).parent


class Loc:
    @staticmethod
    def training_folder(training_id: str) -> Path:
        return Path(f'/resources/training/{training_id}')

    @staticmethod
    def dataset_folder(training_id: str) -> Path:
        return Loc.training_folder(training_id) / 'dataset'

    @staticmethod
    def adapter_folder(checkpoint: NemotronCheckpoint) -> Path:
        folder = Loc.training_folder(checkpoint.training_id)
        if checkpoint.name == 'best':
            return folder / 'adapter'
        return folder / 'adapters' / checkpoint.name


def _format_wer(wer: dict) -> str:
    parts = [f"{key} {value:.4f}" for key, value in wer.items() if key != 'all']
    return f"{wer['all']:.4f} ({', '.join(parts)})"


class Training(LongBrainboxProcess[list[NemotronCheckpoint]]):
    def __init__(self, training_id: str, parameters: NemotronTrainingParameters):
        self.training_id = training_id
        self.parameters = parameters
        self.folder = Loc.training_folder(training_id)

    def unzip_dataset(self):
        dataset = Loc.dataset_folder(self.training_id)
        shutil.rmtree(dataset, ignore_errors=True)
        dataset.mkdir(parents=True)
        with zipfile.ZipFile(self.folder / 'dataset.zip', 'r') as file:
            file.extractall(dataset)
        for manifest in self.parameters.train + self.parameters.dev + self.parameters.replay:
            if not (dataset / manifest).is_file():
                raise ValueError(f"The manifest {manifest} is not in the dataset")

    def arguments(self) -> list[str]:
        p = self.parameters
        dataset = Loc.dataset_folder(self.training_id)
        arguments = ['python3', str(APP_FOLDER / 'train_lora.py'), '--out', str(self.folder)]
        for key, manifests in (('--train', p.train), ('--dev', p.dev), ('--replay', p.replay)):
            for manifest in manifests:
                arguments += [key, str(dataset / manifest)]
        arguments += [
            '--replay-share', str(p.replay_share),
            '--steps', str(p.steps),
            '--batch', str(p.batch),
            '--lr', str(p.lr),
            '--warmup', str(p.warmup),
            '--rank', str(p.rank),
            '--targets', p.targets,
            '--max-loss-per-token', str(p.max_loss_per_token),
            '--augment', str(p.augment),
            '--snr', str(p.snr_min), str(p.snr_max),
            '--eval-every', str(p.eval_every),
            '--dev-limit', str(p.dev_limit),
            '--seed', str(p.seed),
        ]
        if p.replay_batch is not None:
            arguments += ['--replay-batch', str(p.replay_batch)]
        if p.noise_dir is not None:
            arguments += ['--noise-dir', str(dataset / p.noise_dir)]
        if p.keep_intermediate:
            arguments.append('--keep-intermediate')
        return arguments

    def report(self, line: str):
        entry = None
        if line.startswith('{'):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                pass
        if not isinstance(entry, dict) or 'step' not in entry:
            logger.info(line)
            return
        step, steps = entry['step'], self.parameters.steps
        loss = 'skipped' if entry['loss'] is None else f"{entry['loss']:.4f}"
        message = f"Step {step}/{steps}: loss {loss}, skipped {entry['skipped']}, {entry['seconds']} s"
        if 'dev' in entry:
            message += f"; dev WER {_format_wer(entry['dev'])}"
            if entry.get('saved'):
                message += ', the best so far'
        logger.info(message)
        logger.progress(step / steps)

    def train(self):
        env = {**os.environ, 'PYTHONUNBUFFERED': '1'}
        for line in subprocess_streaming_call(self.arguments(), cwd=str(APP_FOLDER), env=env):
            self.report(line)

    def collect_checkpoints(self) -> list[NemotronCheckpoint]:
        log = json.loads((self.folder / 'log.json').read_text())
        evaluations = [s for s in log['steps'] if 'dev' in s]
        result = []
        for entry in evaluations:
            name = f"step-{entry['step']:06d}"
            if (self.folder / 'adapters' / name).is_dir():
                result.append(NemotronCheckpoint(self.training_id, name, entry['step'], entry['dev']['all']))
        saved = [s for s in evaluations if s.get('saved')]
        if saved:
            result.append(NemotronCheckpoint(self.training_id, 'best', saved[-1]['step'], saved[-1]['dev']['all']))
        return result

    def execute(self) -> list[NemotronCheckpoint]:
        logger.info(f"Training parameters: {self.parameters}")
        with logger.section("Unpacking the dataset"):
            self.unzip_dataset()
        with logger.section("Training the adapter"):
            self.train()
        return self.collect_checkpoints()
