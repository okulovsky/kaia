1. Install the `WakewordTraining` decider.
2. Set the same model name in all three launchers and the same wake words in the generation and training launchers. Production defaults are defined in [settings.py](settings.py).
3. Run [generation](run_generation.py), [dataset preparation](run_preparation.py), then [training](run_training.py). The default production profile for `computer_v1` targets 4000 positive and 20 hard-negative WAVs.

For a small verification run, use the [manual smoke instructions](specs/004-wakeword-wav-pipelines/manual-smoke-run.md).
