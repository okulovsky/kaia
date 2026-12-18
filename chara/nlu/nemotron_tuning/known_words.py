"""
The words the model has to know, each said alone by many voices: a training set made from a list of words.

The skills of Kaia know their words in advance (contacts, shopping items, rooms): the model is tuned to these words,
and the phrases around them stay new to it. The voices are VoxCPM2 voices designed from descriptions (voices.py),
on the research BrainBox.
"""
import hashlib
import io
import json
import random
import time
from pathlib import Path
import numpy as np
import soundfile
from brainbox.deciders import VoxCPM
from brainbox.framework import BrainBoxSetup
from chara.common import Chara
from chara.nlu.nemotron_tuning import manifest, voices
from chara.nlu.nemotron_tuning.common import data_folder

SAMPLE_RATE = 16000
PAD = 0.3  # seconds of silence before and after the word
BATCH = 16
ERROR_RETRIES = 3
ERROR_PAUSE = 10  # seconds before the failed jobs are sent again, times the round
DOWN = 4  # when all of at least this many jobs keep failing, the decider is down


def words_of(manifests: list[Path]) -> list[tuple[str, str]]:
    """The pairs (word, locale) of the rows with a word in the slot, each pair once, in the order of the manifests"""
    pairs = {}
    for path in manifests:
        for row in manifest.read(path):
            if row.get('word'):
                pairs.setdefault((row['word'], row['language']), None)
    return list(pairs)


def as_said_alone(word: str) -> str:
    """The text of a clip with the word alone, as Nemotron writes it"""
    return word[0].upper() + word[1:] + '.'


def speech_span(samples: np.ndarray, rate: int) -> float:
    """Seconds from the first to the last 20 ms frame within 35 dB of the loudest one and above -50 dBFS, 0 for silence"""
    width = int(0.02 * rate)
    count = len(samples) // width
    if count == 0:
        return 0.0
    frames = samples[:count * width].reshape(count, width)
    db = 20 * np.log10(np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-9)
    loud = np.where(db > max(-50.0, db.max() - 35.0))[0]
    if db.max() <= -50.0 or len(loud) == 0:
        return 0.0
    return float((loud[-1] + 1 - loud[0]) * width / rate)


def resample(samples: np.ndarray, rate: int, target: int = SAMPLE_RATE) -> np.ndarray:
    """Band-limited resampling through the spectrum: enough for clips of a few seconds"""
    count = round(len(samples) * target / rate)
    return np.fft.irfft(np.fft.rfft(samples)[:count // 2 + 1], count) * count / len(samples)


def padded(samples: np.ndarray, seconds: float = PAD, rate: int = SAMPLE_RATE) -> np.ndarray:
    silence = np.zeros(int(seconds * rate), dtype=samples.dtype)
    return np.concatenate([silence, samples, silence])


def is_good(span: float, word: str) -> bool:
    """The speech of the clip is as long as the word needs: not silence, not cut, not running on after the word"""
    return 0.15 <= span and 0.04 * len(word) <= span < 1.5 + 0.15 * len(word) - 0.05


def _voice(api, jobs: list[dict], attempt: int) -> list[np.ndarray | None]:
    ids = api.add([
        VoxCPM.new_task().voiceover_with_description(
            as_said_alone(job['word']), voices.description(job['seed'], job['language']),
            seed=(job['seed'] + 1000003 * attempt) % 10 ** 9,
        )
        for job in jobs
    ])
    if isinstance(ids, str):  # api.add gives one id, not a list, for a list of one task
        ids = [ids]
    clips = []
    for job, id in zip(jobs, ids):
        try:
            name = api.join(id)
            samples, rate = soundfile.read(io.BytesIO(api.cache.read(name)), dtype='float32', always_2d=True)
            api.cache.delete(name)
            clips.append(np.clip(resample(samples.mean(axis=1), rate), -1, 1))
        except Exception as error:
            print(f'{job["id"]}: {type(error).__name__} ...{str(error)[-400:]}', flush=True)
            clips.append(None)
    return clips


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


def _jobs(words: list[tuple[str, str]], voices_per_word: int, seed: int) -> list[dict]:
    """The id and the voice of a clip come from its word, not from its place in `words`: a run continues with a changed list"""
    jobs = []
    for word, language in dict.fromkeys(words):
        word_id = _digest(f'{language} {word}')[:10]
        jobs.extend(dict(id=f'{word_id}-{voice:02d}', word=word, language=language,
                         seed=int(_digest(f'{seed} {word_id} {voice}'), 16) % 10 ** 6) for voice in range(voices_per_word))
    random.Random(seed).shuffle(jobs)
    return jobs


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def voice_words_alone(out: Path, words: list[tuple[str, str]], voices_per_word: int = 10, attempts: int = 2, seed: int = 0):
    """
    Every word of `words` (pairs of the word and its locale) said alone by `voices_per_word` voices:
    `out`/words-alone.jsonl and `out`/wavs at 16 kHz, with PAD seconds of silence around the word. A clip without speech
    or running on is voiced again with another seed, up to `attempts` times, then it goes to `out`/rejected.jsonl.
    A job the decider fails is sent again after a pause, ERROR_RETRIES times, and then rejected with the reason `error`;
    when all the jobs of a batch fail, at least DOWN of them and of different words, the run stops with an error.
    A stopped run continues where it stopped, also with a changed list of words, and voices the `error` jobs again.
    """
    jobs = _jobs(words, voices_per_word, seed)
    (out/'wavs').mkdir(parents=True, exist_ok=True)
    accepted_path, rejected_path = out/'words-alone.jsonl', out/'rejected.jsonl'
    # A clip rejected for its quality is done; one the decider failed is voiced again and leaves rejected.jsonl
    rejected_rows = [row for row in _rows(rejected_path) if row.get('reason', 'quality') == 'quality']
    rejected_path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rejected_rows))
    done = {row['id'] for row in _rows(accepted_path) + rejected_rows}
    todo = [job for job in jobs if job['id'] not in done]
    print(f'{len(todo)} clips to voice, {len(done)} done before', flush=True)

    api = Chara.Apis.brainbox_api
    BrainBoxSetup().up(VoxCPM).execute(api)
    with open(accepted_path, 'a') as accepted, open(rejected_path, 'a') as rejected:
        for start in range(0, len(todo), BATCH):
            waiting, reasons = todo[start:start + BATCH], {}
            for attempt in range(attempts):
                failed, pending = [], waiting
                # A job that fails is sent again with the same seed: the decider may be restarting, that is not the clip
                for retry in range(ERROR_RETRIES):
                    if retry > 0:
                        time.sleep(ERROR_PAUSE * retry)
                    erred = []
                    for job, clip in zip(pending, _voice(api, pending, attempt)):
                        if clip is None:
                            erred.append(job)
                            continue
                        span = speech_span(clip, SAMPLE_RATE)
                        if not is_good(span, job['word']):
                            failed.append(job)
                            # After an `error` attempt the job had one real attempt less: it stays `error`, voiced again
                            reasons.setdefault(job['id'], 'quality')
                            continue
                        soundfile.write(out/'wavs'/f'{job["id"]}.wav', padded(clip), SAMPLE_RATE, subtype='PCM_16')
                        row = dict(id=job['id'], audio=f'wavs/{job["id"]}.wav', text=as_said_alone(job['word']),
                                   language=job['language'], word=job['word'], group='alone', voice=f'voxcpm2#{job["seed"]}',
                                   attempt=attempt, speech_seconds=round(span, 3))
                        accepted.write(json.dumps(row, ensure_ascii=False) + '\n')
                    pending = erred
                    if not pending:
                        break
                # One word the decider always fails is not the decider down: a resumed batch may be that word alone
                words_failed = {(job['word'], job['language']) for job in pending}
                if len(pending) >= DOWN and len(pending) == len(waiting) and len(words_failed) > 1:
                    raise RuntimeError(f'VoxCPM failed all {len(pending)} jobs {ERROR_RETRIES} times; run again when it works')
                reasons.update({job['id']: 'error' for job in pending})
                waiting = failed + pending
                if not waiting:
                    break
            for job in waiting:
                rejected.write(json.dumps(dict(job, reason=reasons[job['id']]), ensure_ascii=False) + '\n')
            accepted.flush()
            rejected.flush()
            print(f'{min(start + BATCH, len(todo))}/{len(todo)}', flush=True)


if __name__ == '__main__':
    # The words of the test in unseen carriers (build_dataset.py), each said alone by 10 voices
    datasets = data_folder()
    voice_words_alone(datasets/'words-alone', words_of([datasets/'piper'/'unseen'/'words-unseen.jsonl']))
