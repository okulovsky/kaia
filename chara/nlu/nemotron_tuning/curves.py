"""
The columns of the comparison table at every saved step of a training, to see how the model learned.

Every checkpoint step-NNNNNN of a training with `keep_intermediate` (train.py) is exported at one strength, installed in
Nemotron and run on the sets of the table as Kaia runs them (compare.py). The sets are manifests in $datasets/ (common.py):
    unseen:  phrases in carriers the training never sees (build_dataset.py), by group: new, names and control are the
             columns Made-up word, Long name and Ordinary word, recognized exactly / almost (at most 25% wrong letters);
    general: FLEURS, real people reading ordinary sentences: the WER, with the language given;
    real:    the labelled voice commands of build_dataset.copy_real: how many are recognized word for word.
Any other set with a word in the slot gets its exact and close share under its key: e.g. `domain`, real words of other
languages (food, streets, names) with their `accepted` spellings, or a sample of the training words.
A column without rows is NaN, not 0.
"""
import math
from dataclasses import dataclass
from pathlib import Path
import pandas
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from foundation_kaia.logging import HtmlReport, Logger
from chara.common import Chara
from chara.nlu.nemotron_tuning import compare, manifest, metrics
from chara.nlu.nemotron_tuning.common import data_folder, run_folder
from chara.nlu.nemotron_tuning.export import export


@dataclass(frozen=True)
class TableSet:
    manifest: str  # relative to $datasets
    system: str    # one of compare.SYSTEMS


SETS = {
    'unseen': TableSet('piper/unseen/words-unseen.jsonl', 'nemotron-languages'),
    'general': TableSet('general/words-test.jsonl', 'nemotron-forced'),
    'real': TableSet('real/real.jsonl', 'nemotron-languages'),
}

GROUPS = {'new': 'made_up', 'names': 'long_name', 'control': 'ordinary'}

TITLES = {
    'made_up': 'Made-up word, %',
    'long_name': 'Long name, %',
    'ordinary': 'Ordinary word, %',
    'domain': 'Domain words, %',
    'fleurs_wer': 'FLEURS WER, lower is better',
    'real_commands': 'Real commands, word for word',
}


def _shares(column: str, rows: list[dict]) -> dict:
    if not rows:
        return {f'{column}_exact': math.nan, f'{column}_close': math.nan}
    summary = metrics.summary(rows)
    return {f'{column}_exact': 100 * summary['slot_exact'], f'{column}_close': 100 * summary['slot_close']}


def table_row(results: dict[str, list[dict]]) -> dict:
    """The columns of the table from the rows of compare.results, by the keys of SETS"""
    row = {}
    for key, rows in results.items():
        if key == 'general':
            row['fleurs_wer'] = metrics.word_error_rate(rows, [r['hypothesis'] for r in rows])['all'] if rows else math.nan
        elif key == 'real':
            row['real_commands'] = sum(manifest.normalize(r['text']) == manifest.normalize(r['hypothesis'])
                                       for r in rows) if rows else math.nan
        elif key == 'unseen':
            for group, column in GROUPS.items():
                row.update(_shares(column, [r for r in rows if r.get('group') == group]))
        else:
            row.update(_shares(key, metrics.with_slot(rows)))
    return row


def base_row(model: str | None = None, sets: dict[str, TableSet] = SETS, folder: Path | None = None) -> dict:
    """
    The columns of the model before the training, the step 0 of the curves. Compare with the base converted as the
    checkpoints are (export at the strength 0): the stock GGUF of the decider is converted by another tool.
    """
    return dict(step=0, **table_row({k: compare.results(s.manifest, s.system, model, folder) for k, s in sets.items()}))


def base_model(run: str, folder: Path | None = None) -> str:
    """
    The model before the training, converted as the checkpoints are: a checkpoint of `run` exported at the strength 0,
    `best` if there is one, as export.py makes the base
    """
    checkpoints = Chara.from_folder(run_folder(run, folder)/'training').result
    if not checkpoints:
        raise ValueError(f'No checkpoints in {run}')
    checkpoint = next((c for c in checkpoints if c.name == 'best'), checkpoints[0])
    return export(run, checkpoint.name, 0.0, model=f'{run}-base', folder=folder)


def checkpoint_rows(run: str, strength: float, sets: dict[str, TableSet] = SETS, folder: Path | None = None) -> list[dict]:
    """
    The columns of the table for every checkpoint step-NNNNNN of the training `run`, by step, each exported at `strength`
    and installed in Nemotron as <run>-<checkpoint>-<strength>. The exports and the runs are cached: a stopped call continues.
    """
    checkpoints = Chara.from_folder(run_folder(run, folder)/'training').result
    steps = sorted((c for c in checkpoints if c.name != 'best'), key=lambda c: c.step)
    if not steps:
        raise ValueError(f'No checkpoints step-NNNNNN in {run}: train it with keep_intermediate=True')
    rows = []
    for checkpoint in steps:
        model = export(run, checkpoint.name, strength, folder=folder)
        results = {k: compare.results(s.manifest, s.system, model, folder) for k, s in sets.items()}
        rows.append(dict(step=checkpoint.step, **table_row(results)))
    return rows


def passes_per_step(train: list[str], batch: int, replay_share: float, folder: Path | None = None) -> float:
    """The share of the training manifests `train` that one step goes through"""
    count = sum(len(manifest.read(data_folder(folder)/name)) for name in train)
    return batch * (1 - replay_share) / count


def _panels(row: dict) -> list[tuple[str, tuple[str, ...]]]:
    keys = list(TITLES) + sorted({k.rsplit('_', 1)[0] for k in row if k.endswith('_close')} - set(TITLES))
    panels = []
    for key in keys:
        title = TITLES.get(key, f'{key}, %')
        if f'{key}_close' in row:
            panels.append((title, (f'{key}_exact', f'{key}_close')))
        elif key in row:
            panels.append((title, (key,)))
    return panels


def plot(rows: list[dict], base: dict, passes_per_step: float) -> Figure:
    """A panel per column, the steps below and the passes over the training set above, the base at step 0 and dashed"""
    panels = _panels(rows[0])
    columns = min(3, len(panels))
    lines = (len(panels) + columns - 1) // columns
    figure = Figure(figsize=(4.5 * columns, 3.4 * lines + 0.4))
    axes = figure.subplots(lines, columns, squeeze=False).flatten()
    for ax, (title, names) in zip(axes, panels):
        # One legend for the figure: blue is exact, orange almost; a column of one value is black
        colors = ('tab:blue', 'tab:orange') if len(names) > 1 else ('black',)
        for name, color in zip(names, colors):
            steps = [r['step'] for r in rows]
            values = [r[name] for r in rows]
            if name in base:
                steps, values = [base['step']] + steps, [base[name]] + values
                ax.axhline(base[name], color=color, linestyle='--', linewidth=1)
            ax.plot(steps, values, marker='o', color=color)
        ax.set_title(title)
        ax.set_xlabel('step')
        ax.grid(alpha=0.3)
        top = ax.secondary_xaxis('top', functions=(lambda s: s * passes_per_step, lambda p: p / passes_per_step))
        top.set_xlabel('passes over the training set')
    for ax in axes[len(panels):]:
        figure.delaxes(ax)
    figure.legend(handles=[Line2D([], [], color='tab:blue', marker='o', label='exact'),
                           Line2D([], [], color='tab:orange', marker='o', label='almost: at most 25% of the letters wrong'),
                           Line2D([], [], color='gray', linestyle='--', label='before the training')],
                  loc='upper center', ncol=3, frameon=False)
    figure.tight_layout(rect=(0, 0, 1, 1 - 0.4 / (3.4 * lines + 0.4)))
    return figure


def report(run: str, rows: list[dict], base: dict, passes_per_step: float, folder: Path | None = None) -> Path:
    """The table of the steps and the curves in $runs/<run>/curves.html, the picture also in curves.png"""
    out = run_folder(run, folder)
    figure = plot(rows, base, passes_per_step)
    figure.savefig(out/'curves.png', dpi=120, bbox_inches='tight')
    with HtmlReport(out/'curves.html'):
        logger = Logger()
        logger.log(pandas.DataFrame([base] + rows).round(3))
        logger.log(figure)
    return out/'curves.html'


if __name__ == '__main__':
    # A training of train.py with keep_intermediate, at the strength chosen with compare.py (README, step 3)
    run, strength = 'run2', 0.4
    rows = checkpoint_rows(run, strength)
    print(report(run, rows, base_row(base_model(run)), passes_per_step(['words-train.jsonl'], batch=4, replay_share=0.3)))
