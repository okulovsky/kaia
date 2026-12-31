"""Chara owns the study. Each BrainBox job trains one independent model."""

import logging
import os
import shutil
import time
from dataclasses import replace
from statistics import median
from uuid import uuid4

import optuna
from optuna.trial import TrialState
from sqlalchemy.pool import NullPool

from brainbox.deciders.voice_analysis.wakeword_training.runtime.checkpoints import (
    checkpoint_rank,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import (
    read_json,
    write_json,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import identity
from brainbox.deciders.voice_analysis.wakeword_training.runtime.portable_results import (
    verify_result,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.state import history


def suggest(trial, settings, prune_below):
    steps = trial.suggest_categorical("stage1_steps", [10000, 20000, 50000, 100000, 200000])
    fractions = [
        trial.suggest_categorical(f"stage{stage}_fraction", [0.05, 0.1, 0.2])
        for stage in (2, 3)
    ]
    rates = [trial.suggest_float("lr1", 3e-5, 1e-3, log=True)]
    for stage in (2, 3):
        rates.append(rates[-1] * trial.suggest_float(f"lr{stage}_factor", 0.03, 0.5, log=True))
    positive = trial.suggest_categorical("positive_count", [16, 32, 48, 64])
    hard = trial.suggest_categorical("hard_negative_fraction", [1 / 6, 1 / 3, 1 / 2, 2 / 3])
    negative = round((128 - positive) * hard)
    return replace(
        settings,
        optuna_timeout_hours=0,
        optuna_trial=True,
        prune_below_recall=prune_below,
        stage_steps=[steps, *(round(steps * fraction) for fraction in fractions)],
        stage_learning_rates=rates,
        max_negative_weight=trial.suggest_float("max_negative_weight", 300, 6000, log=True),
        batch_counts={
            "positive": positive,
            "adversarial_negative": negative,
            "background": 128 - positive - negative,
        },
        accumulation_examples=trial.suggest_categorical("accumulation_examples", [64, 128, 256, 512]),
        layer_dim=trial.suggest_categorical("layer_dim", [64, 128, 256, 512]),
        dropout=trial.suggest_float("dropout", 0, 0.4),
        weight_decay=trial.suggest_categorical("weight_decay", [0, 1e-6, 1e-5, 1e-4, 1e-3]),
        warmup_fraction=trial.suggest_categorical("warmup_fraction", [0.05, 0.1, 0.2, 0.3]),
        hold_fraction=trial.suggest_categorical("hold_fraction", [0.1, 0.2, 1 / 3, 0.5]),
    ).validate()


def pruning_threshold(trials):
    recalls = [
        trial.user_attrs["stage2_recall"]
        for trial in trials
        if trial.state == TrialState.COMPLETE and trial.user_attrs["stage2_recall"] is not None
    ]
    return median(recalls) if len(recalls) >= 5 else None


def trial_summary(folder, limit, elapsed):
    events = history(folder)
    validations = [event for event in events if event["type"] == "validation"]
    best = max(validations, key=lambda event: checkpoint_rank(event, limit))
    eligible = [
        event["recall"] for event in validations
        if event["stage"] <= 2 and event["window_fp_per_hour"] <= limit
    ]
    return {
        "recall": best["recall"],
        "window_fp_per_hour": best["window_fp_per_hour"],
        "stage2_recall": max(eligible, default=None),
        "pruned": any(event["type"] == "pruned" for event in events),
        "elapsed_seconds": elapsed,
    }


def _publish(output, folder, winner, limit):
    reference = read_json(folder / "complete.json")["reference"]
    manifest = verify_result(folder, reference)
    if (output / "complete.json").exists():
        previous = read_json(output / "complete.json")["reference"]
        if previous == reference:
            verify_result(output, reference)
            return
    model = read_json(folder / "config.json")["model_name"] + ".onnx"
    # Stage the full verified export before replacing the previous model.
    names = [name for name in manifest["hashes"] if name != model]
    names.extend(["result-manifest.json", model])
    for name in names:
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".pending")
        shutil.copyfile(folder / name, temporary)
    for name in names:
        target = output / name
        os.replace(target.with_name(target.name + ".pending"), target)
    verify_result(output, reference)
    write_json(output / "optuna/best-trial.json", {
        "number": winner.number, "parameters": winner.params, **winner.user_attrs,
    })
    write_json(output / "complete.json", read_json(folder / "complete.json"))
    metrics = winner.user_attrs
    if metrics["pruned"]:
        logging.warning(
            "Selected a checkpoint from trial %d, which was pruned after stage 2 of 3. "
            "Recall: %.6f. False-positive windows per hour: %.6f.",
            winner.number, metrics["recall"], metrics["window_fp_per_hour"],
        )
    if metrics["window_fp_per_hour"] > limit:
        logging.warning(
            "No checkpoint met the limit of %.6f false-positive windows per hour. "
            "Selected trial %d with the lowest rate: %.6f.",
            limit, winner.number, metrics["window_fp_per_hour"],
        )


def run_search(pipeline):
    from chara import Chara

    output = pipeline.output
    settings = pipeline.settings
    root = output / "optuna"
    config = root / "search-config.json"
    signature = identity({
        "settings": replace(settings, optuna_timeout_hours=0).canonical(),
        "corpus_id": pipeline.manifest["corpus_id"],
        "requirements": pipeline.requirements,
        "search_version": 1,
    })
    if config.exists():
        if read_json(config)["identity"] != signature:
            raise ValueError("Training request changed; choose a new output folder")
        if (root / "trials").exists() and not (root / "study.sqlite3").is_file():
            raise ValueError("Optuna study is missing; restore study.sqlite3 before resuming")
    elif any(path.name != ".wakeword.lock" for path in output.iterdir()):
        raise ValueError("Output is not empty; choose a new output folder")
    budget = settings.optuna_timeout_hours * 3600
    write_json(config, {
        "identity": signature,
        "settings": settings.canonical(),
        "corpus_id": pipeline.manifest["corpus_id"],
    })
    study = optuna.create_study(
        study_name="wakeword",
        storage=optuna.storages.RDBStorage(
            url="sqlite:///" + (root / "study.sqlite3").as_posix(),
            engine_kwargs={"poolclass": NullPool},
        ),
        direction="maximize",
        load_if_exists=True,
    )
    limit = settings.target_window_fp_per_hour
    trials = study.get_trials(deepcopy=False)
    if not trials:
        study.enqueue_trial({
            "stage1_steps": 20000, "stage2_fraction": 0.1, "stage3_fraction": 0.1,
            "lr1": 1e-4, "lr2_factor": 0.1, "lr3_factor": 0.1,
            "positive_count": 32, "hard_negative_fraction": 1 / 3,
            "max_negative_weight": 1500, "accumulation_examples": 128,
            "layer_dim": 128, "dropout": 0, "weight_decay": 0,
            "warmup_fraction": 0.2, "hold_fraction": 1 / 3,
        })
    spent = sum(t.user_attrs["elapsed_seconds"] for t in trials if t.state.is_finished())
    pending = next((t for t in trials if t.state == TrialState.RUNNING), None)
    while spent < budget or pending is not None:
        # Seed each suggestion independently so a restart does not reset TPE's sequence.
        number = pending.number if pending else len(trials)
        study.sampler = optuna.samplers.TPESampler(seed=(settings.seed + number) % 2**32)
        # Optuna's ask() creates a new trial. Reattach to an interrupted trial instead.
        trial = optuna.trial.Trial(study, pending._trial_id) if pending else study.ask()
        folder = root / "trials" / f"{trial.number:06d}"
        params = suggest(trial, settings, pruning_threshold(trials))
        summary_path = folder / "trial-summary.json"
        if spent >= budget and not (folder / "complete.json").exists():
            break
        if summary_path.exists():
            summary = read_json(summary_path)
        else:
            started = time.monotonic()
            if not (folder / "complete.json").exists():
                Chara.start(root / "orchestration" / uuid4().hex)
                Chara.call(lambda: pipeline.run_trial(folder, params), "optuna_trial")()
            summary = trial_summary(folder, limit, time.monotonic() - started)
            snapshot = read_json(folder / "data-snapshot.json")
            background = snapshot["resource_manifest_sha256"]
            if study.user_attrs.get("background", background) != background:
                raise ValueError("Background changed during the search; choose a new output folder")
            study.set_user_attr("background", background)
            write_json(summary_path, summary)
        for key, value in summary.items():
            trial.set_user_attr(key, value)
        rank = checkpoint_rank(summary, limit)
        if summary["pruned"]:
            trial.report(rank[1], step=2)
            study.tell(trial, state=TrialState.PRUNED)
        else:
            study.tell(trial, rank[1])
        spent += summary["elapsed_seconds"]
        pending = None
        trials = study.get_trials(deepcopy=False)
    finished = [trial for trial in trials if trial.state in (TrialState.COMPLETE, TrialState.PRUNED)]
    winner = max(finished, key=lambda t: checkpoint_rank(t.user_attrs, limit))
    folder = root / "trials" / f"{winner.number:06d}"
    _publish(output, folder, winner, limit)
    return pipeline._result()
