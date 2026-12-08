import os
import shutil
from typing import Iterable
from foundation_kaia.logging import Logger, HtmlReport
from foundation_kaia.marshalling import FileLike, FileLikeHandler
from foundation_kaia.brainbox_utils import subprocess_streaming_call, BrainboxReportItem
from interface import NemotronTrainingInterface, NemotronTrainingParameters, NemotronCheckpoint
from training import Training, Loc, APP_FOLDER

CONVERTER_REPO = '/home/app/repo'
CONVERTER_PYTHON = '/home/app/converter/bin/python'


class NemotronTrainingService(NemotronTrainingInterface):
    def train(self,
              training_id: str,
              parameters: NemotronTrainingParameters,
              dataset: Iterable[bytes] | FileLike) -> Iterable[BrainboxReportItem[list[NemotronCheckpoint]]]:
        path = Loc.training_folder(training_id)
        shutil.rmtree(path, ignore_errors=True)
        os.makedirs(path)
        with open(path / 'dataset.zip', 'wb') as file:
            for bts in FileLikeHandler.to_bytes_iterable(dataset):
                file.write(bts)
        return Training(training_id, parameters).start_process(str(path / 'log.html'))

    def export(self, checkpoint: NemotronCheckpoint, strength: float = 1.0, outtype: str = 'q8_0') -> FileLike:
        adapter = Loc.adapter_folder(checkpoint)
        if not adapter.is_dir():
            raise ValueError(f"No adapter for {checkpoint}")
        export_folder = Loc.training_folder(checkpoint.training_id) / 'export'
        name = f'{checkpoint.name}-{strength}'
        merged = export_folder / f'{name}-merged'
        gguf = export_folder / f'{name}.{outtype}.gguf'
        os.makedirs(export_folder, exist_ok=True)
        logger = Logger()
        # The converter unpacks the .nemo into the temporary folder, several GB: not in the container
        env = {**os.environ, 'PYTHONUNBUFFERED': '1', 'TMPDIR': str(export_folder)}
        with HtmlReport(export_folder / f'{name}.html'):
            try:
                for line in subprocess_streaming_call(
                    ['python3', str(APP_FOLDER / 'merge_lora.py'), '--adapter', str(adapter), '--strength', str(strength), '--out', str(merged)],
                    cwd=str(APP_FOLDER), env=env,
                ):
                    logger.info(line)
                for line in subprocess_streaming_call(
                    ['python3', str(APP_FOLDER / 'export_gguf.py'), '--merged', str(merged), '--out', str(gguf),
                     '--nemo-speech', CONVERTER_REPO, '--converter-python', CONVERTER_PYTHON, '--outtype', outtype],
                    cwd=str(APP_FOLDER), env=env,
                ):
                    logger.info(line)
            finally:
                shutil.rmtree(merged, ignore_errors=True)
        return gguf

    def delete(self, training_id: str) -> None:
        shutil.rmtree(Loc.training_folder(training_id))
