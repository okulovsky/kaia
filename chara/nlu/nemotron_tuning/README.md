# Fine-tuning Nemotron to hear any word

Nemotron is fine-tuned with LoRA on the BrainBox decider `NemotronTraining`, the adapter is merged into the weights,
converted to the GGUF of NeMo-Speech.cpp and installed as a model of the decider `Nemotron`. The decider stays as it is,
only the model file changes.

All the scripts run from PyCharm in the environment of Kaia, with the research BrainBox running
(`brainbox/run_default.py`). Install the decider once with `brainbox/deciders/voice_analysis/nemotron_training/run.py`:
it builds the image and runs the self-test; without a GPU it trains on the CPU.
Their settings are in their `__main__`, the files are in `Chara.Apis.content_folder/nlu/nemotron-tuning`
(`common.py`):

- `$datasets/`: the manifests and their audio. The paths of the manifests in the scripts are relative to it.
- `$runs/<run>/training`, `$runs/<run>/export-<model>`: the Chara caches of a training and of its exports.
- `$compare/<manifest>/`: the results of `compare.py`.

## Data

A manifest is a JSON line per utterance: `{"audio": "wavs/x.wav", "text": "Позвони Сакуре.", "language": "ru-RU"}`,
the audio path relative to the manifest, the text written as Nemotron writes it (a capital letter, final punctuation).
The phrases with a word in the slot also have `word` and `group`: `control` with ordinary words, `names` with the long
names of the testbed, `new` with made-up words (`words.py`).

The VoxCPM2 dataset goes to `$datasets/` as it is unpacked: `words-train.jsonl`, `words-ordinary.jsonl`, their `-part1`,
`dev/words-test.jsonl` (the dev set that picks the step) and `general/words-test.jsonl` (FLEURS, the check that real speech
is not harmed).

`build_dataset.py` makes such sets with Piper from `dataset.json` of Ultimate NLU, into `$datasets/piper/`: the test set,
the training set without its words and speakers, the test in unseen carriers and the dev set. `copy_real` makes a test set
of real recordings labelled in a `labels.json`.

## Steps

1. `train.py`: trains the adapter. The dev set is evaluated every `eval_every` steps; the log of the job shows the loss
   of each step and the dev WER by language and group. The adapter with the best dev WER is the checkpoint `best`,
   if an evaluation beat the base model. With `keep_intermediate` the adapter of each evaluation is kept too,
   as `step-NNNNNN`. To train a run anew, delete `$runs/<run>` with its exports.
   - A batch comes from one source, `replay_share` is the share of the steps taken from `replay`.
     `replay_batch` makes these batches smaller: real clips are longer.
   - `targets`: `attention` (the least), `encoder` (attention and feed-forward of the encoder),
     `all` (also the projections, the joint and the language prompt). The LSTM predictor cannot take LoRA.
   - Speed, gain and noise are added on the fly, each with the probability `augment`; `noise_dir` takes recorded noise
     in `$datasets/`, e.g. MUSAN.
   - The loss starts at about 1 per token. An utterance above `max_loss_per_token` is skipped; many skips mean bad data.
2. `export.py`: merges a checkpoint at a strength, converts it and installs it in Nemotron under a name.
   Then `StreamingSTTService(..., nemotron_model=<name>)` uses it. Give each export its own name, or restart Nemotron:
   a running decider keeps the model it has loaded under that name. An export under a name that was used with another
   checkpoint or strength is an error. The strength 0 gives the base model converted the same way, the one to compare with.
   The GGUF of each export also stays in the training folder of the decider: `NemotronTraining.new_task().delete(<run>)`
   removes a training with its exports.
3. `compare.py`: models on a manifest, as Kaia runs them (streaming, q8_0). Compare the tuned model with the base exported
   at the strength 0, not with the stock GGUF of the decider: the converter keeps the 48 pointwise convolutions of the
   encoder in F16, the stock GGUF has them in q8_0. Installing a model under a name drops the old results of that name.
   On `general/words-test.jsonl` the WER of the tuned model should stay within about 0.01 of the base;
   if it grew more, export at a lower strength. On `dev/words-test.jsonl` it prints the made-up words by group:
   `new` should get better, `control` should not get worse.
