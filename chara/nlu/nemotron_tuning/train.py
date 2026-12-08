from pathlib import Path
from brainbox.deciders import NemotronTraining
from chara.common import Chara, brainbox_training_pipeline
from chara.nlu.nemotron_tuning.common import data_folder, run_folder, zip_manifests


def _train(run: str, parameters: NemotronTraining.Parameters, data: Path) -> list[NemotronTraining.Checkpoint]:
    @Chara.phase
    def dataset():
        return zip_manifests(
            data,
            parameters.train + parameters.dev + parameters.replay,
            [parameters.noise_dir] if parameters.noise_dir else [],
            Chara.current.folder/'dataset.zip',
        )

    result = Chara.call(brainbox_training_pipeline)(NemotronTraining.new_task().train(run, parameters, dataset))
    checkpoints = [NemotronTraining.Checkpoint(**c) for c in result]
    for checkpoint in checkpoints:
        print(f'{checkpoint.name}: step {checkpoint.step}, dev WER {checkpoint.dev_wer}')
    return checkpoints


def train(run: str, parameters: NemotronTraining.Parameters, folder: Path | None = None) -> list[NemotronTraining.Checkpoint]:
    """
    Trains a LoRA adapter on NemotronTraining under the training id `run`. The manifests of `parameters` are relative to $datasets/.
    The cache is in $runs/`run`/training: a stopped run joins its job again. To train anew, delete $runs/`run` as a whole:
    its exports are of the old training.
    """
    Chara.start(run_folder(run, folder)/'training')
    return Chara.call(_train)(run, parameters, data_folder(folder))


if __name__ == '__main__':
    # The best model of the VoxCPM2 dataset: dev WER 0.282 -> 0.161 on CPU, export it at the strength 0.4
    train('run1', NemotronTraining.Parameters(
        train=['words-train-part1.jsonl'], replay=['words-ordinary-part1.jsonl'], replay_share=0.3,
        dev=['dev/words-test.jsonl'], dev_limit=120, batch=4, steps=1500, warmup=100, eval_every=1500,
    ))
    # Both parts, about 2.3 passes, every evaluation kept
    #train('run2', NemotronTraining.Parameters(
    #    train=['words-train.jsonl'], replay=['words-ordinary.jsonl'], replay_share=0.3,
    #    dev=['dev/words-test.jsonl'], batch=4, steps=6000, eval_every=300, keep_intermediate=True,
    #))
