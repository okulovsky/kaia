"""
The speech recognition systems of Kaia side by side on a manifest, through the research BrainBox as Kaia runs them.
A Nemotron model installed by export.py is compared with `nemotron_model`, the stock one without it.
whisper-kenlm uses the KenLM that deploy_ultimate_nlu deployed, so deploy the NLU of the dataset first;
a running WhisperKenLM keeps its old LM until it is restarted.
"""
import json
import time
import wave
from pathlib import Path
from avatar.daemon import StreamingSTTService
from brainbox.deciders import Nemotron, WhisperKenLM
from chara.common import Chara
from chara.nlu.nemotron_tuning import manifest, metrics
from chara.nlu.nemotron_tuning.common import data_folder, default_folder

LANGUAGES = ('en', 'de', 'ru')
CHUNK_SIZE = 7056


def nemotron_chunks(data: bytes) -> list[bytes]:
    return [data[i:i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)]


def nemotron_auto(api, data: bytes, name: str, model: str | None, language: str) -> str:
    result = api.execute(Nemotron.new_task().transcribe_stream(nemotron_chunks(data), language='auto', model=model))
    return StreamingSTTService.read_final_text(api.cache.read_file(result).content)


def nemotron_forced(api, data: bytes, name: str, model: str | None, language: str) -> str:
    """One stream in the language of the manifest, as when the language is given"""
    result = api.execute(Nemotron.new_task().transcribe_stream(nemotron_chunks(data), language=language, model=model))
    return StreamingSTTService.read_final_text(api.cache.read_file(result).content)


def nemotron_languages(api, data: bytes, name: str, model: str | None, language: str) -> str:
    result = api.execute(Nemotron.new_task().transcribe_stream_languages(nemotron_chunks(data), languages=list(LANGUAGES), model=model))
    streams = StreamingSTTService.read_finals_by_stream(api.cache.read_file(result).content)
    return StreamingSTTService.choose_text(streams, LANGUAGES)


def whisper(weight: float):
    def transcribe(api, data: bytes, name: str, model: str | None, language: str) -> str:
        api.cache.upload(name, data)
        return api.execute(WhisperKenLM.new_task().transcribe(name, weight=weight, languages=list(LANGUAGES)))
    return transcribe


SYSTEMS = {
    'whisper': whisper(0),
    'whisper-kenlm': whisper(0.5),
    'nemotron-auto': nemotron_auto,
    'nemotron-forced': nemotron_forced,
    'nemotron-languages': nemotron_languages,
}


def duration(data_path: str) -> float:
    with wave.open(data_path) as w:
        return w.getnframes() / w.getframerate()


def results_name(system: str, model: str | None) -> str:
    return f'{system}-{model}.jsonl' if model and system.startswith('nemotron') else f'{system}.jsonl'


def forget(model: str, folder: Path | None = None) -> list[Path]:
    """Deletes the results of the Nemotron model `model`: after a new GGUF under its name they belong to another model"""
    stale = [path for manifest_folder in sorted(((folder or default_folder())/'$compare').glob('*'))
             for system in SYSTEMS if system.startswith('nemotron')
             for path in [manifest_folder/results_name(system, model)] if path.is_file()]
    for path in stale:
        path.unlink()
    return stale


def run(api, system: str, items: list[dict], out: Path, model: str | None) -> list[dict]:
    path = out/results_name(system, model)
    done = {}
    if path.is_file():
        done = {r['audio']: r for r in map(json.loads, path.read_text().splitlines())}
    with open(path, 'a') as file:
        for index, item in enumerate(items):
            if item['audio'] in done:
                continue
            data = Path(item['audio']).read_bytes()
            begin = time.perf_counter()
            hypothesis = SYSTEMS[system](api, data, f'compare-{Path(item["audio"]).name}', model, item['language'])
            row = dict(item, hypothesis=hypothesis, seconds=time.perf_counter() - begin)
            done[item['audio']] = row
            file.write(json.dumps(row, ensure_ascii=False) + '\n')
            file.flush()
            if (index + 1) % 50 == 0:
                print(f'{system}: {index + 1}/{len(items)}', flush=True)
    # The fields of the manifest as it is now (a spelling may have been added since), the hypothesis from the run
    return [dict(i, hypothesis=done[i['audio']]['hypothesis'], seconds=done[i['audio']]['seconds']) for i in items]


def compare_folder(manifest_name: str, folder: Path | None = None) -> Path:
    return (folder or default_folder())/'$compare'/Path(manifest_name).with_suffix('').as_posix().replace('/', '-')


def results(manifest_name: str, system: str, nemotron_model: str | None = None, folder: Path | None = None) -> list[dict]:
    """The rows of the manifest $datasets/`manifest_name` with the `hypothesis` of `system`, run as compare() runs them"""
    out = compare_folder(manifest_name, folder)
    out.mkdir(parents=True, exist_ok=True)
    return run(Chara.Apis.brainbox_api, system, manifest.read(data_folder(folder)/manifest_name), out, nemotron_model)


def compare(manifest_name: str, systems: tuple[str, ...] = ('nemotron-languages',), nemotron_model: str | None = None,
            folder: Path | None = None) -> Path:
    """
    Runs `systems` on the manifest $datasets/`manifest_name`. The results are in $compare/<manifest>/<system>.jsonl
    (<system>-<model>.jsonl with `nemotron_model`), and a stopped run continues. Returns the path of the report.
    """
    items = manifest.read(data_folder(folder)/manifest_name)
    out = compare_folder(manifest_name, folder)
    total = sum(duration(i['audio']) for i in items)

    reports = []
    for system in systems:
        rows = results(manifest_name, system, nemotron_model, folder)
        rtf = sum(r['seconds'] for r in rows) / total
        wer = metrics.word_error_rate(rows, [r['hypothesis'] for r in rows])
        exact = sum(manifest.normalize(r['text']) == manifest.normalize(r['hypothesis']) for r in rows)
        lines = [f'{system}: {len(rows)} utterances, {total:.0f} s of audio, RTF {rtf:.2f}, exact {exact}', f'WER {wer}']
        slotted = metrics.with_slot(rows)
        if slotted:
            lines += metrics.table(slotted)
        reports.extend(lines + [''])
        print('\n'.join(lines), flush=True)
    report = out/f'report-{nemotron_model or "base"}.txt'
    report.write_text('\n'.join(reports))
    return report


if __name__ == '__main__':
    # Real speech must not get worse: keep the WER of the tuned model within about 0.01 of the base exported by export.py
    compare('general/words-test.jsonl', nemotron_model='run1-base')
    compare('general/words-test.jsonl', nemotron_model='multilingual-tuned')
    # The made-up words, by group
    #compare('dev/words-test.jsonl', nemotron_model='run1-base')
    #compare('dev/words-test.jsonl', nemotron_model='multilingual-tuned')
