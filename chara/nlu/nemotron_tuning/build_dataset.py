"""
Builds the speech datasets for the fine-tuning of Nemotron with Piper on the research BrainBox, into $datasets/ of common.py.
The texts come from dataset.json of Ultimate NLU. The dev set of `voice_texts` has texts that are not in its training set,
and speakers too where a language has enough of them. Russian has only four Piper voices: add real recordings or cloned voices.
"""
import json
import random
import shutil
from pathlib import Path
import requests
from brainbox.deciders import Piper
from brainbox.deciders.voice_generation.piper.app.model import PiperModelSpec
from brainbox.framework import BrainBoxSetup
from chara.common import Chara
from chara.nlu.scripts.common import default_ultimate_nlu_folder
from chara.nlu.nemotron_tuning import manifest, words as made_up
from chara.nlu.nemotron_tuning.common import data_folder

PIPER_VOICES = 'https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/'
# Checked on ordinary phrases: Nemotron does not understand de_DE-mls and de_DE-ramona, and thorsten_emotional has
# whispering and drunk speakers. Multi-speaker voices give the variety; l2arctic is English with foreign accents.
VOICES = {
    'en': ['en_US-libritts_r-medium', 'en_GB-vctk-medium', 'en_US-arctic-medium', 'en_US-l2arctic-medium', 'en_US-lessac-medium',
           'en_US-amy-medium', 'en_US-kristin-medium', 'en_GB-alan-medium', 'en_US-ryan-medium'],
    'de': ['de_DE-thorsten-high', 'de_DE-thorsten-medium', 'de_DE-karlsson-low', 'de_DE-eva_k-x_low', 'de_DE-pavoque-low', 'de_DE-kerstin-low'],
    'ru': ['ru_RU-irina-medium', 'ru_RU-ruslan-medium', 'ru_RU-denis-medium', 'ru_RU-dmitri-medium'],
}
# Never in the training set. Thorsten is the same person in both voices
TEST_VOICES = {
    'en': ['en_US-lessac-medium', 'en_US-amy-medium', 'en_GB-alan-medium', 'en_US-ryan-medium'],
    'de': ['de_DE-thorsten-high', 'de_DE-thorsten-medium', 'de_DE-karlsson-low', 'de_DE-eva_k-x_low'],
    'ru': ['ru_RU-irina-medium', 'ru_RU-ruslan-medium'],
}
BATCH = 32


def piper_catalog() -> dict:
    reply = requests.get(PIPER_VOICES + 'voices.json', timeout=60)
    reply.raise_for_status()
    return reply.json()


def speakers(catalog: dict, language: str, per_voice: int, rnd: random.Random) -> list[tuple[str, int | None]]:
    """(voice, speaker) pairs: a sample of the speakers of each multi-speaker voice"""
    result = []
    for voice in VOICES[language]:
        count = catalog[voice]['num_speakers']
        if count == 1:
            result.append((voice, None))
        else:
            result.extend((voice, s) for s in sorted(rnd.sample(range(count), min(per_voice, count))))
    return result


def spec(catalog: dict, voice: str) -> PiperModelSpec:
    files = catalog[voice]['files']
    model = next(f for f in files if f.endswith('.onnx'))
    return PiperModelSpec(config_url=PIPER_VOICES + model + '.json', url=PIPER_VOICES + model)


def split(items: list, dev_share: float, rnd: random.Random) -> tuple[list, list]:
    items = list(items)
    rnd.shuffle(items)
    dev_count = int(round(len(items) * dev_share)) if len(items) >= 5 else 0
    return items[dev_count:], items[:dev_count]


def plan(texts_by_language: dict, catalog: dict, per_text: int, speakers_per_voice: int, dev_share: float, rnd: random.Random) -> list[dict]:
    jobs = []
    for language, texts in texts_by_language.items():
        train_texts, dev_texts = split(sorted(texts), dev_share, rnd)
        allowed = [s for s in speakers(catalog, language, speakers_per_voice, rnd) if s[0] not in TEST_VOICES[language]]
        train_speakers, dev_speakers = split(allowed, dev_share, rnd)
        # With too few speakers to hold any out, the dev set differs from the training set only in the texts
        dev_speakers = dev_speakers or train_speakers
        for part, part_texts, part_speakers in (('train', train_texts, train_speakers), ('dev', dev_texts, dev_speakers)):
            for text in part_texts:
                for voice, speaker in rnd.sample(part_speakers, min(per_text, len(part_speakers))):
                    jobs.append(dict(part=part, text=text, language=language, voice=voice, speaker=speaker))
    return jobs


def speaker_name(voice: str, speaker: int | None) -> str:
    return voice if speaker is None else f'{voice}#{speaker}'


def voice_over(jobs: list[dict], catalog: dict, out: Path, part_names: dict[str, str]):
    """Voices the jobs and writes a manifest per part that has any; the fields of a job besides the voice go to its record"""
    (out/'wavs').mkdir(parents=True, exist_ok=True)
    api = Chara.Apis.brainbox_api
    BrainBoxSetup().up(Piper).execute(api)
    for voice in sorted({j['voice'] for j in jobs}):
        print('Installing the voice', voice)
        api.execute(Piper.new_task().download_model(voice, spec(catalog, voice)))
    records = {part: [] for part in part_names}
    for start in range(0, len(jobs), BATCH):
        batch = jobs[start:start + BATCH]
        results = api.execute([Piper.new_task().voiceover(j['text'], model=j['voice'], speaker=j['speaker']) for j in batch])
        for index, (job, result) in enumerate(zip(batch, results)):
            name = f'{job["part"]}-{start + index:06d}.wav'
            (out/'wavs'/name).write_bytes(api.cache.read_file(result).content)
            extra = {k: v for k, v in job.items() if k not in ('part', 'text', 'language', 'voice', 'speaker')}
            records[job['part']].append(dict(
                audio=f'wavs/{name}', text=job['text'], language=manifest.LOCALES[job['language']],
                voice=speaker_name(job['voice'], job['speaker']),
                **extra,
            ))
        print(f'{min(start + BATCH, len(jobs))}/{len(jobs)}', flush=True)
    for part, file_name in part_names.items():
        if records[part]:
            manifest.write(out/file_name, records[part])
            print(part, len(records[part]), 'utterances in', out/file_name)


def read_dataset() -> list[dict]:
    """dataset.json of Ultimate NLU, see chara/nlu/scripts"""
    return json.loads((default_ultimate_nlu_folder()/'dataset.json').read_text())


def voice_texts(out: Path, dataset: list[dict], per_text: int = 3, speakers_per_voice: int = 60, dev_share: float = 0.1,
                limit: int | None = None, seed: int = 0):
    """
    The texts of `dataset` voiced by many Piper speakers, `per_text` speakers per text: `out`/train.jsonl, `out`/dev.jsonl
    and `out`/wavs. `limit` takes that many texts per language, for a quick check.
    """
    rnd = random.Random(seed)
    texts_by_language = {}
    for record in dataset:
        if record['language'] in VOICES:
            texts_by_language.setdefault(record['language'], set()).add(manifest.as_model_writes(record['text']))
    if limit is not None:
        texts_by_language = {l: set(rnd.sample(sorted(t), min(limit, len(t)))) for l, t in texts_by_language.items()}
    catalog = piper_catalog()
    jobs = plan(texts_by_language, catalog, per_text, speakers_per_voice, dev_share, rnd)
    print(f'{len(jobs)} utterances: ' + ', '.join(f'{l} {sum(j["language"] == l for j in jobs)}' for l in texts_by_language))

    voice_over(jobs, catalog, out, dict(train='train.jsonl', dev='dev.jsonl'))


def voice_words(out: Path, dataset: list[dict], hold_out: tuple[Path, ...] = (), test_per_group: int = 100, unseen_per_group: int = 0,
                train_per_language: int = 0, train_ordinary: int = 0, speakers_per_voice: int = 60, test_speakers_share: float = 0.2,
                seed: int = 0):
    """
    Phrases with made-up words, never in the texts of `dataset`, into `out`:
    words-test.jsonl, `test_per_group` phrases per language and group (control, names, new);
    words-unseen.jsonl, `unseen_per_group` phrases per language and group in carriers the training never sees;
    words-train.jsonl, `train_per_language` training phrases with made-up words per language;
    words-ordinary.jsonl, `train_ordinary` phrases of `dataset` without names per language.
    The words and the speakers of the manifests `hold_out` are not used: the test measures hearing and not memory.
    """
    rnd = random.Random(seed)
    known = {w for r in dataset for w in manifest.normalize(r['text']).split()}
    held_out = [r for path in hold_out for r in manifest.read(path)]
    known |= {w for r in held_out for w in manifest.normalize(r['text']).split()}
    held_out_speakers = {r['voice'] for r in held_out if 'voice' in r}
    catalog = piper_catalog()
    jobs = []
    for language in made_up.LANGUAGES:
        all_speakers = speakers(catalog, language, speakers_per_voice, rnd)
        many = [s for s in all_speakers if s[1] is not None]
        test_speakers = [s for s in all_speakers if s[0] in TEST_VOICES[language]]
        test_speakers += rnd.sample(many, int(len(many) * test_speakers_share))
        test_speakers = [s for s in test_speakers if speaker_name(*s) not in held_out_speakers]
        train_speakers = [s for s in all_speakers if s not in test_speakers and speaker_name(*s) not in held_out_speakers]
        test = [p for group in made_up.GROUPS for p in made_up.phrases(language, group, test_per_group, rnd, known)]
        unseen = [p for group in made_up.GROUPS for p in made_up.phrases(language, group, unseen_per_group, rnd, known, made_up.UNSEEN_SKILLS)]
        train = made_up.phrases(language, 'new', train_per_language, rnd, known)
        # Names of the dataset would teach the `names` group of the test
        texts = sorted({r['text'].replace('**', '') for r in dataset
                        if r['language'] == language and not any(v['name'] == 'person' for v in r['values'])})
        ordinary = [dict(text=t, word='', group='ordinary', skill='', language=language)
                    for t in rnd.sample(texts, min(train_ordinary, len(texts)))]
        for part, part_phrases, part_speakers in (('test', test, test_speakers), ('unseen', unseen, test_speakers), ('train', train, train_speakers), ('ordinary', ordinary, train_speakers)):
            if part_phrases and not part_speakers:
                raise ValueError(f'No {language} speakers are left for {part}: they are all in `hold_out`')
            for phrase in part_phrases:
                voice, speaker = rnd.choice(part_speakers)
                jobs.append(dict(phrase, part=part, text=manifest.as_model_writes(phrase['text']), voice=voice, speaker=speaker))
    print(f'{len(jobs)} utterances, test ' + str(sum(j['part'] == 'test' for j in jobs)))
    voice_over(jobs, catalog, out, {'test': 'words-test.jsonl', 'unseen': 'words-unseen.jsonl', 'train': 'words-train.jsonl', 'ordinary': 'words-ordinary.jsonl'})


def copy_real(out: Path, labels: Path, audio_folder: Path):
    """
    Recordings of real voices as a test set: `out`/real.jsonl and `out`/real.
    `labels`: [{"file": ..., "language": "ru", "text": ...}], the files are in `audio_folder`
    """
    (out/'real').mkdir(parents=True, exist_ok=True)
    records = []
    for label in json.loads(labels.read_text()):
        if not label.get('text') or label.get('language') not in manifest.LOCALES:
            continue
        shutil.copy(audio_folder/label['file'], out/'real'/Path(label['file']).name)
        records.append(dict(audio=f'real/{Path(label["file"]).name}', text=manifest.as_model_writes(label['text']),
                            language=manifest.LOCALES[label['language']]))
    manifest.write(out/'real.jsonl', records)
    print(len(records), 'recordings in', out/'real.jsonl')


if __name__ == '__main__':
    data = data_folder()/'piper'
    # The test set: 100 phrases per language and group
    voice_words(data/'test', read_dataset())
    # The training set: nothing from the test, neither words nor speakers
    #voice_words(data/'train', read_dataset(), hold_out=(data/'test'/'words-test.jsonl',), test_per_group=0, train_per_language=5000, train_ordinary=1000)
    # The second test, in carriers the training never sees: 30 phrases per language and group
    #voice_words(data/'unseen', read_dataset(), hold_out=(data/'train'/'words-train.jsonl',), test_per_group=0, unseen_per_group=30)
    # The dev set that chooses the step: another seed, the speakers of the training held out
    #voice_words(data/'dev', read_dataset(), hold_out=(data/'train'/'words-train.jsonl',), test_per_group=10, seed=1)
