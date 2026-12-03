# Fine-tuning Nemotron to hear any word

These scripts build a test of how Nemotron hears words it does not know, fine-tune Nemotron with LoRA, merge the LoRA
into the weights, convert the model to the GGUF of NeMo-Speech.cpp and install it as a model of the decider.
The decider stays as it is, only the model file changes.

## Environments

All scripts are run from the root of the repository.

1. **Kaia** (the repository environment, with Docker): `build_dataset.py`, `compare.py`, `install_gguf.py`. They use the research
   BrainBox, as the scripts of the NLU do: start it with `python brainbox/run_default.py`.
2. **Training** (a GPU machine; Python 3.12): `train_lora.py`, `merge_lora.py`, `evaluate.py`, `export_gguf.py`.

       python3.12 -m venv .venv-tuning
       .venv-tuning/bin/pip install -r chara/nlu/nemotron_tuning/requirements.txt

3. **Converter** of NeMo-Speech.cpp, at the commit the decider is built from (`NEMO_SPEECH_COMMIT` in
   `brainbox/deciders/voice_analysis/nemotron/controller.py`):

       git clone https://github.com/NVIDIA/NeMo-Speech.cpp && git -C NeMo-Speech.cpp checkout 1a7e945f3e5553bc51995a1a7ec361ccee3c7280
       python3.12 -m venv NeMo-Speech.cpp/.venv && NeMo-Speech.cpp/.venv/bin/pip install -r NeMo-Speech.cpp/requirements.txt

   Since 1a7e945 the converter keeps the pointwise weights in F16 in Q8 exports, so an older checkout gives another GGUF.

## Data

A manifest is a JSON line per utterance: `{"audio": "wavs/x.wav", "text": "Позвони Сакуре.", "language": "ru-RU"}`,
the audio path relative to the manifest, the text written as Nemotron writes it (a capital letter, final punctuation).
`<folder>/dataset.json` below is the dataset of the NLU, made by `chara/nlu/scripts/create_dataset.py`.

1. **Made-up words**, `words.py`: carriers of four skills (call, meeting, shopping, room) with a word in the slot. The test has three
   groups: `control` with ordinary words, `names` with the long names of the testbed, `new` with made-up words.

       # The test set: 100 phrases per language and group
       python chara/nlu/nemotron_tuning/build_dataset.py words --dataset <folder>/dataset.json --out <test>
       # The training set: nothing from the test, neither words nor speakers
       python chara/nlu/nemotron_tuning/build_dataset.py words --dataset <folder>/dataset.json --hold-out <test>/words-test.jsonl \
           --out <data> --test-per-group 0 --train-per-language 5000 --train-ordinary 1000
       # The second test, in carriers the training never sees: 30 phrases per language and group
       python chara/nlu/nemotron_tuning/build_dataset.py words --dataset <folder>/dataset.json --hold-out <data>/words-train.jsonl \
           --out <unseen> --test-per-group 0 --unseen-per-group 30

   It writes `words-test.jsonl`, `words-unseen.jsonl`, `words-train.jsonl` and `words-ordinary.jsonl` (phrases of the dataset without names).
   The carriers of `words-test.jsonl` are also in the training set, so choose a model by `words-unseen.jsonl`.
   The Piper voices are in `VOICES` and `TEST_VOICES` of `build_dataset.py`. Russian and German have few of them:
   add real recordings or cloned voices for these languages.
2. **Real voices, the test set**: record the commands with the testbed (`chara/nlu/testbed/run_inference_brainbox.py`, which takes
   the port of the research BrainBox, then `chara/nlu/testbed/run_testbed.py`; the recordings are in `data/nlu-testbed/brainbox/cache`)
   and label them in `labels.json`, `[{"file": ..., "language": "ru", "text": ...}]`:

       python chara/nlu/nemotron_tuning/build_dataset.py real --labels labels.json --audio-dir <folder> --out <data>

3. **General speech**, for `--replay` and for the regression check: a few thousand utterances per language,
   as manifests in the same format, for example from [FLEURS](https://huggingface.co/datasets/google/fleurs):
   `<general>/train.jsonl` from the `train` split for `--replay`, and `<general>/test.jsonl` for the check and
   `<general>/dev.jsonl` for the dev set from two separate parts of the `validation` split. Keep `dev.jsonl` small:
   `--dev-limit` takes 300 utterances at random from all the `--dev` manifests together.
   The text is `raw_transcription` through `manifest.as_model_writes`. Leave the clips with digits out of `--replay`,
   or the model learns to write numbers as digits.
4. **The dev set** chooses the step, so it needs phrases and real speech, as two manifests for `--dev`. The phrases come from
   another seed, with the training set held out: its speakers do not go to the dev set, and the test voices stay.

       python chara/nlu/nemotron_tuning/build_dataset.py words --dataset <folder>/dataset.json --hold-out <data>/words-train.jsonl \
           --out <dev> --test-per-group 10 --seed 1

## Steps

1. Baseline, in the environment of Kaia, through BrainBox as Kaia runs the systems. The report is in `<baseline>/report.txt`.
   `whisper-kenlm` takes the KenLM that `deploy_ultimate_nlu` deployed, so deploy the NLU of the dataset first;
   a running WhisperKenLM keeps its old LM until it is restarted:

       python chara/nlu/nemotron_tuning/compare.py --manifest <test>/words-test.jsonl --out <baseline>

   The general speech and the real voices, in the training environment:

       python chara/nlu/nemotron_tuning/evaluate.py --manifest <data>/real.jsonl --out <baseline>/real.json
       python chara/nlu/nemotron_tuning/evaluate.py --manifest <general>/test.jsonl --out <baseline>/general.json

2. Training, for a first run:

       python chara/nlu/nemotron_tuning/train_lora.py --train <data>/words-train.jsonl --train <data>/words-ordinary.jsonl \
           --replay <general>/train.jsonl --dev <dev>/words-test.jsonl --dev <general>/dev.jsonl --out <run> --steps 3000

   - It evaluates the dev set every `--eval-every` steps and keeps the best adapter in `<run>/adapter`. If the adapter
     beat the base model on the dev set (or with `--always-merge`), it is merged into `<run>/merged`.
   - `<run>/log.json` has the loss and the skipped utterances of each step, and the dev WER in total, by language and
     by the `group` of the manifest at each evaluation.
   - The defaults are `--targets all`, `--replay-share 0.5`, batch 16, lr 1e-4 and rank 16.
   - A batch comes from one source, `--replay-share` is the share of the steps taken from `--replay`.
     `--replay-batch` makes these batches smaller: real clips are longer and the memory of the loss grows with the length of the clip and of the text.
   - `--targets`: `attention` (the least), `encoder` (attention and feed-forward of the encoder),
     `all` (also the projections, the joint and the language prompt). The LSTM predictor cannot take LoRA.
   - Speed, gain and noise are added on the fly, each with the probability `--augment` (0.5; `--augment 0` turns them off);
     `--noise-dir` takes recorded noise, e.g. MUSAN.
   - The loss starts at about 1 per token. An utterance above `--max-loss-per-token` is skipped; many skips mean bad data.
   - A CPU is enough only for the check at the end of this file; train on a GPU.

3. The tuned model on the same sets. `new` should get better, `control` should not get worse, and the general WER should not
   grow by more than 0.5-1 point. With the slot fields in the manifest `evaluate.py` prints the table of `compare.py`:

       python chara/nlu/nemotron_tuning/evaluate.py --manifest <unseen>/words-unseen.jsonl --model <run>/merged --out <run>/unseen.json
       python chara/nlu/nemotron_tuning/evaluate.py --manifest <test>/words-test.jsonl --model <run>/merged --out <run>/words.json
       python chara/nlu/nemotron_tuning/evaluate.py --manifest <data>/real.jsonl --model <run>/merged --out <run>/real.json
       python chara/nlu/nemotron_tuning/evaluate.py --manifest <general>/test.jsonl --model <run>/merged --out <run>/general.json

4. If the general WER grew, merge the adapter at a lower strength and evaluate again. Take the highest strength that keeps
   the general WER within the limit:

       python chara/nlu/nemotron_tuning/merge_lora.py --adapter <run>/adapter --strength 0.4 --out <run>/merged-0.4

5. GGUF of the chosen merge (it needs about 8 GB of free disk for the temporary .nemo files, and the converter unpacks the .nemo into /tmp):

       python chara/nlu/nemotron_tuning/export_gguf.py --merged <run>/merged-0.4 --out <run>/nemotron-tuned.q8_0.gguf \
           --nemo-speech NeMo-Speech.cpp --converter-python NeMo-Speech.cpp/.venv/bin/python

6. In Kaia: install the GGUF as a model of the decider. The decider checks the file and adds it to its `installation.yaml`:

       python chara/nlu/nemotron_tuning/install_gguf.py --gguf <run>/nemotron-tuned.q8_0.gguf --name multilingual-tuned

   Give each GGUF its own `--name`, or restart the Nemotron decider: a running decider keeps the model it has loaded
   under that name. Then `StreamingSTTService(..., nemotron_model='multilingual-tuned')` uses it. `evaluate.py` decodes
   offline, while Kaia streams, so the last check is `compare.py` with the streaming decider:

       python chara/nlu/nemotron_tuning/compare.py --manifest <unseen>/words-unseen.jsonl --out <run>/compare \
           --systems nemotron-languages --nemotron-model multilingual-tuned

## Checking that everything runs

A few minutes on a CPU, with the base model and two training steps:

    python chara/nlu/nemotron_tuning/build_dataset.py tts --dataset <folder>/dataset.json --out <data> --limit 3 --per-text 2 --speakers-per-voice 3
    python chara/nlu/nemotron_tuning/build_dataset.py real --labels labels.json --audio-dir <folder> --out <data>
    head -4 <data>/real.jsonl > <data>/dev_small.jsonl
    python chara/nlu/nemotron_tuning/train_lora.py --train <data>/train.jsonl --dev <data>/dev_small.jsonl --out <run> \
        --steps 2 --batch 2 --eval-every 2 --dev-limit 2 --warmup 1 --always-merge --device cpu
    python chara/nlu/nemotron_tuning/export_gguf.py --merged <run>/merged --out <run>/tuned.q8_0.gguf --nemo-speech ... --converter-python ...

An exported GGUF differs from the direct conversion of the original `.nemo` by the same converter only in the tensors
LoRA was put on.

## Things the scripts work around (Transformers 5.20)

- The labels of the processor do not fit the model. `tokenizer.json` splits the words differently from the SentencePiece
  model the checkpoint was trained with, and the model closes every text with its language tag (`<en-US>`). With these
  labels the training teaches the splitting, not the words. So the labels are made with the SentencePiece model of
  the `.nemo`, with the tag.
- The config has `layerdrop` 0.1, the checkpoint was trained without it (`stochastic_depth_drop_prob: 0`). A dropped
  layer is skipped for the whole batch, so it is turned off.
- The processor starts `decoder_input_ids` with its `<blank>` = 13088, outside of the model's vocabulary;
  the model's blank is `config.blank_token_id` = 13087.
- `model(..., labels=...)` falls back to the causal LM loss; the RNN-T loss is computed with torchaudio.
- `convert_model.py` reads `.nemo`, so `export_gguf.py` maps the Transformers weights back to NeMo's names
  by their values on the original model.
