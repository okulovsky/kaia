import io
import json
import random
import math
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
import numpy as np
import soundfile
from chara.nlu.nemotron_tuning import common, compare, curves, export, known_words, manifest, metrics, voices, words


class MadeUpWordsTestCase(TestCase):
    def test_same_seed_same_words(self):
        first = words.made_up_words('ru', words.NAME, 20, random.Random(1), set())
        second = words.made_up_words('ru', words.NAME, 20, random.Random(1), set())
        self.assertEqual(first, second)

    def test_known_words_are_not_generated(self):
        known = set()
        taken = words.made_up_words('de', words.THING, 200, random.Random(1), known)
        again = words.made_up_words('de', words.THING, 200, random.Random(1), known)
        self.assertEqual(200, len(set(taken)))
        self.assertEqual(set(), {w.lower() for w in taken} & {w.lower() for w in again})

    def test_case(self):
        rnd = random.Random(1)
        self.assertTrue(words.made_up_word('en', words.NAME, rnd)[0].isupper())
        self.assertTrue(words.made_up_word('en', words.THING, rnd)[0].islower())
        self.assertTrue(words.made_up_word('de', words.THING, rnd)[0].isupper())
        self.assertTrue(words.made_up_word('ru', words.PLACE, rnd)[0].islower())

    def test_names_go_only_to_the_skills_with_names(self):
        for language in words.LANGUAGES:
            result = words.phrases(language, 'names', 40, random.Random(1), set())
            self.assertEqual({'call', 'meeting'}, {p['skill'] for p in result})
            self.assertEqual(set(words.NAMES[language]), {p['word'] for p in result})

    def test_every_group_and_skill_makes_a_phrase_with_the_word(self):
        for language in words.LANGUAGES:
            for group in words.GROUPS:
                for phrase in words.phrases(language, group, 8, random.Random(1), set()):
                    self.assertIn(phrase['word'], phrase['text'])
                    self.assertNotIn('{', phrase['text'])

    def test_unseen_carriers_are_not_in_the_training_carriers(self):
        for language in words.LANGUAGES:
            seen = {c for skill in words.SKILLS[language].values() for c in skill.carriers}
            unseen = {c for skill in words.UNSEEN_SKILLS[language].values() for c in skill.carriers}
            self.assertEqual(set(), seen & unseen)

    def test_every_group_makes_an_unseen_phrase_with_the_word(self):
        for language in words.LANGUAGES:
            for group in words.GROUPS:
                for phrase in words.phrases(language, group, 8, random.Random(1), set(), words.UNSEEN_SKILLS):
                    self.assertIn(phrase['word'], phrase['text'])
                    self.assertNotIn('{', phrase['text'])

    def test_test_and_train_words_do_not_overlap(self):
        rnd, known = random.Random(1), set()
        test = words.phrases('ru', 'new', 100, rnd, known)
        train = words.phrases('ru', 'new', 100, rnd, known)
        self.assertEqual(set(), {p['word'] for p in test} & {p['word'] for p in train})


class SlotResultTestCase(TestCase):
    def test_all_is_right(self):
        result = metrics.slot_result('Позвони Бахуру, пожалуйста.', 'Бахуру', 'позвони бахуру пожалуйста')
        self.assertTrue(result['slot_exact'])
        self.assertEqual(0, result['neighbour_errors'])
        self.assertEqual(2, result['neighbour_words'])

    def test_close_spelling_is_not_a_neighbour_error(self):
        result = metrics.slot_result('Добавь мумзики в список покупок.', 'мумзики', 'Добавь мамзики в список покупок.')
        self.assertFalse(result['slot_exact'])
        self.assertTrue(result['slot_close'])
        self.assertEqual(0, result['neighbour_errors'])
        self.assertEqual('мамзики', result['heard'])

    def test_word_split_in_two_is_still_the_slot(self):
        result = metrics.slot_result('Call Kirishima.', 'Kirishima', 'call kiri shima')
        self.assertTrue(result['slot_exact'])
        self.assertEqual(0, result['neighbour_errors'])

    def test_broken_neighbours_are_counted(self):
        result = metrics.slot_result('Ruf Todoroki sofort an.', 'Todoroki', 'roof the rocky so fort on')
        self.assertFalse(result['slot_close'])
        self.assertEqual(3, result['neighbour_errors'])

    def test_empty_hypothesis(self):
        result = metrics.slot_result('Call Kirishima.', 'Kirishima', '')
        self.assertEqual(1.0, result['slot_errors'])
        self.assertEqual(1, result['neighbour_errors'])

    def test_word_of_two_words(self):
        result = metrics.slot_result('Turn on the light in the living room.', 'living room', 'turn on the light in the living room')
        self.assertTrue(result['slot_exact'])
        self.assertEqual(0, result['neighbour_errors'])

    def test_only_rows_with_a_word_have_a_slot(self):
        rows = [
            dict(text='Call Anna.', word='Anna', hypothesis='call anna'),
            dict(text='What time is it?', word='', hypothesis='what time is it'),
            dict(text='The winter can be chilly.', hypothesis='the winter can be chilly'),
        ]
        self.assertEqual(rows[:1], metrics.with_slot(rows))

    def test_word_error_rate_of_rows_with_and_without_a_group(self):
        items = [
            dict(text='Call Anna.', language='en-US', group='names'),
            dict(text='The winter can be chilly.', language='en-US'),
        ]
        wer = metrics.word_error_rate(items, ['call anna', 'the winter is chilly'])
        self.assertEqual(dict(names=0.0, all=round(2 / 7, 4)), {k: wer[k] for k in ('names', 'all')})
        self.assertEqual(round(2 / 7, 4), wer['en-US'])

    def test_summary(self):
        rows = [
            dict(text='Call Anna.', word='Anna', hypothesis='call anna'),
            dict(text='Call Kirishima.', word='Kirishima', hypothesis=''),
        ]
        summary = metrics.summary(rows)
        self.assertEqual(2, summary['count'])
        self.assertEqual(0.5, summary['slot_exact'])
        self.assertEqual(0.5, summary['neighbour_wer'])
        self.assertEqual(0.5, summary['empty'])

    def test_the_nearest_accepted_spelling_counts(self):
        text, hypothesis = 'Add sgushchenka to the list.', 'Add sguschenka to the list.'
        self.assertTrue(metrics.slot_result(text, 'sgushchenka', hypothesis, ['sgushchenka', 'sguschenka'])['slot_exact'])
        alone = metrics.slot_result(text, 'sgushchenka', hypothesis)
        self.assertFalse(alone['slot_exact'])
        self.assertTrue(alone['slot_close'])

    def test_summary_uses_the_accepted_spellings(self):
        rows = [dict(text='Add sgushchenka to the list.', word='sgushchenka', accepted=['sgushchenka', 'sguschenka'],
                     hypothesis='Add sguschenka to the list.')]
        self.assertEqual(1.0, metrics.summary(rows)['slot_exact'])

    def test_the_word_itself_is_a_right_spelling_too(self):
        result = metrics.slot_result('Add sgushchenka to the list.', 'sgushchenka', 'Add sgushchenka to the list.', ['sguschenka'])
        self.assertTrue(result['slot_exact'])


def _slotted(group: str, word: str, hypothesis: str) -> dict:
    return dict(text=f'Text {word} now.', word=word, group=group, language='en-US', hypothesis=hypothesis)


class CurvesTestCase(TestCase):
    def test_table_row_counts_the_groups(self):
        unseen = [
            _slotted('new', 'Mumziki', 'Text Mumziki now.'),
            _slotted('names', 'Todoroki', 'Text Todoroky now.'),
            _slotted('control', 'Anna', 'Text Boris now.'),
        ]
        real = [
            dict(text='Turn on the light.', language='en-US', hypothesis='turn on the light'),
            dict(text='Set a timer.', language='en-US', hypothesis='Set the timer.'),
        ]
        general = [dict(text='One two three four.', language='en-US', hypothesis='One two three five.')]
        domain = [dict(_slotted('domain', 'sgushchenka', 'Text sguschenka now.'), accepted=['sgushchenka', 'sguschenka'])]
        row = curves.table_row(dict(unseen=unseen, real=real, general=general, domain=domain))
        self.assertEqual((100, 100), (row['made_up_exact'], row['made_up_close']))
        self.assertEqual((0, 100), (row['long_name_exact'], row['long_name_close']))
        self.assertEqual((0, 0), (row['ordinary_exact'], row['ordinary_close']))
        self.assertEqual((100, 100), (row['domain_exact'], row['domain_close']))
        self.assertEqual(1, row['real_commands'])
        self.assertEqual(0.25, row['fleurs_wer'])

    def test_plot_has_a_panel_per_column(self):
        base = dict(step=0, made_up_exact=4.4, made_up_close=28.9, fleurs_wer=0.123, real_commands=48)
        rows = [
            dict(step=500, made_up_exact=5.0, made_up_close=30.0, fleurs_wer=0.12, real_commands=50),
            dict(step=1000, made_up_exact=8.0, made_up_close=35.0, fleurs_wer=0.125, real_commands=52),
        ]
        figure = curves.plot(rows, base, passes_per_step=0.001)
        titles = sorted(ax.get_title() for ax in figure.axes if ax.lines)
        self.assertEqual(3, len(titles))
        self.assertTrue(titles[0].startswith('FLEURS'))

    def test_a_column_without_rows_is_not_zero(self):
        row = curves.table_row(dict(unseen=[_slotted('new', 'Mumziki', 'Text Mumziki now.')], real=[]))
        self.assertEqual(100, row['made_up_exact'])
        self.assertTrue(math.isnan(row['long_name_exact']))
        self.assertTrue(math.isnan(row['real_commands']))

    def test_another_set_gets_its_own_columns(self):
        row = curves.table_row(dict(train=[_slotted('alone', 'Mumziki', 'Mumsiki.')]))
        self.assertEqual((0, 100), (row['train_exact'], row['train_close']))

    def test_checkpoint_rows_go_by_step_without_best(self):
        checkpoints = [SimpleNamespace(name='step-000600', step=600), SimpleNamespace(name='best', step=600),
                       SimpleNamespace(name='step-000300', step=300)]
        exported = []
        with patch.object(curves.Chara, 'from_folder', return_value=SimpleNamespace(result=checkpoints)), \
                patch.object(curves, 'export', lambda run, checkpoint, strength, folder: exported.append(checkpoint) or checkpoint):
            rows = curves.checkpoint_rows('run', 0.4, sets={})
        self.assertEqual(['step-000300', 'step-000600'], exported)
        self.assertEqual([300, 600], [r['step'] for r in rows])

    def test_a_training_without_step_checkpoints_is_an_error(self):
        with patch.object(curves.Chara, 'from_folder', return_value=SimpleNamespace(result=[SimpleNamespace(name='best', step=600)])):
            with self.assertRaises(ValueError):
                curves.checkpoint_rows('run', 0.4, sets={})

    def test_the_base_is_exported_from_best(self):
        checkpoints = [SimpleNamespace(name='step-000300', step=300), SimpleNamespace(name='best', step=300)]
        with patch.object(curves.Chara, 'from_folder', return_value=SimpleNamespace(result=checkpoints)), \
                patch.object(curves, 'export', MagicMock(return_value='run-base')) as export_mock:
            self.assertEqual('run-base', curves.base_model('run'))
        export_mock.assert_called_once_with('run', 'best', 0.0, model='run-base', folder=None)

    def test_passes_per_step(self):
        with tempfile.TemporaryDirectory() as folder:
            data = common.data_folder(Path(folder))
            data.mkdir()
            manifest.write(data/'train.jsonl', [dict(audio=f'{i}.wav', text='Call Anna.', language='en-US') for i in range(1000)])
            self.assertAlmostEqual(4 * 0.7 / 1000, curves.passes_per_step(['train.jsonl'], batch=4, replay_share=0.3, folder=Path(folder)))


class CompareTestCase(TestCase):
    def test_results_have_the_fields_of_the_manifest_as_it_is_now(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            item = dict(audio=str(out/'a.wav'), text='Add sgushchenka.', language='en-US', word='sgushchenka')
            (out/'nemotron-forced-m.jsonl').write_text(json.dumps(dict(item, hypothesis='Add sguschenka.', seconds=1.0)) + '\n')
            rows = compare.run(None, 'nemotron-forced', [dict(item, accepted=['sguschenka'])], out, 'm')
        self.assertEqual(['sguschenka'], rows[0]['accepted'])
        self.assertEqual('Add sguschenka.', rows[0]['hypothesis'])

    def test_the_forced_system_gets_the_language_of_the_row(self):
        languages = []
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(compare.SYSTEMS, {'nemotron-forced': lambda api, data, name, model, language: languages.append(language) or ''}):
            out = Path(folder)
            (out/'a.wav').write_bytes(b'RIFF')
            compare.run(None, 'nemotron-forced', [dict(audio=str(out/'a.wav'), text='Ruf Anna an.', language='de-DE')], out, 'm')
        self.assertEqual(['de-DE'], languages)


class ManifestTestCase(TestCase):
    def test_yo_is_the_same_as_ye(self):
        self.assertEqual(manifest.normalize('Ещё раз!'), manifest.normalize('еще раз'))

    def test_model_writes_without_the_stars_of_paraphrasing(self):
        self.assertEqual('Come on, call Kagami already!', manifest.as_model_writes('come on**, call Kagami already!'))


class ExportTestCase(TestCase):
    def test_another_checkpoint_under_the_same_name_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'export-tuned.json'
            first = dict(training_id='run1', checkpoint='best', step=1500, strength=0.4)
            export.check_arguments(path, first)
            export.check_arguments(path, first)
            with self.assertRaises(ValueError):
                export.check_arguments(path, dict(first, strength=0.3))

    def test_the_results_of_a_reinstalled_model_are_forgotten(self):
        with tempfile.TemporaryDirectory() as folder:
            results = Path(folder)/'$compare'/'general-words-test'
            results.mkdir(parents=True)
            for name in ('nemotron-languages-tuned.jsonl', 'nemotron-auto-tuned.jsonl', 'nemotron-languages-x-tuned.jsonl',
                         'nemotron-languages.jsonl'):
                (results/name).write_text('{}')
            forgotten = compare.forget('tuned', Path(folder))
            self.assertEqual(['nemotron-auto-tuned.jsonl', 'nemotron-languages-tuned.jsonl'], sorted(p.name for p in forgotten))
            self.assertEqual(['nemotron-languages-x-tuned.jsonl', 'nemotron-languages.jsonl'], sorted(p.name for p in results.iterdir()))

    def test_a_noise_folder_without_wav_files_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            manifest.write(data/'train.jsonl', [dict(audio='a.wav', text='Call Anna.', language='en-US')])
            (data/'a.wav').write_bytes(b'RIFF')
            with self.assertRaises(ValueError):
                common.zip_manifests(data, ['train.jsonl'], ['musan'], data/'out'/'dataset.zip')


class KnownWordsTestCase(TestCase):
    def test_words_of_the_manifests_once_per_language(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder)/'first.jsonl', Path(folder)/'second.jsonl'
            manifest.write(first, [
                dict(audio='a.wav', text='Call Anna.', language='en-US', word='Anna'),
                dict(audio='b.wav', text='What time is it?', language='en-US', word=''),
            ])
            manifest.write(second, [
                dict(audio='c.wav', text='Ruf Anna an.', language='de-DE', word='Anna'),
                dict(audio='d.wav', text='Call Anna now.', language='en-US', word='Anna'),
            ])
            self.assertEqual([('Anna', 'en-US'), ('Anna', 'de-DE')], known_words.words_of([first, second]))

    def test_a_word_alone_is_written_as_nemotron_writes_it(self):
        self.assertEqual('Шорле.', known_words.as_said_alone('шорле'))
        self.assertEqual('Mumziki.', known_words.as_said_alone('Mumziki'))

    def test_speech_span(self):
        rate = 16000
        self.assertEqual(0.0, known_words.speech_span(np.zeros(rate, dtype=np.float32), rate))
        tone = np.zeros(rate, dtype=np.float32)
        tone[4000:12000] = 0.3 * np.sin(2 * np.pi * 440 * np.arange(8000) / rate)
        self.assertAlmostEqual(0.5, known_words.speech_span(tone, rate), delta=0.05)

    def test_resample_keeps_the_tone(self):
        tone = np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)
        result = known_words.resample(tone, 48000, 16000)
        self.assertEqual(16000, len(result))
        self.assertEqual(440, int(np.argmax(np.abs(np.fft.rfft(result)))))

    def test_errors_of_the_decider_do_not_use_up_the_attempts(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)
        calls = []

        def voice(api, jobs, attempt):
            calls.append((len(jobs), attempt))
            if len(calls) == 1:
                return [None] * len(jobs)
            return [np.zeros(16000) if job['word'] == 'Silence' else tone for job in jobs]

        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, '_voice', voice), \
                patch.object(known_words, 'BrainBoxSetup'), patch.object(known_words.Chara, 'Apis'), \
                patch.object(known_words.time, 'sleep'):
            known_words.voice_words_alone(Path(folder), [('Anna', 'en-US'), ('Silence', 'en-US')], voices_per_word=1, attempts=2)
            accepted = [json.loads(l) for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines()]
            rejected = [json.loads(l) for l in (Path(folder)/'rejected.jsonl').read_text().splitlines()]
            frames = soundfile.info(str(Path(folder)/accepted[0]['audio'])).frames
        self.assertEqual(['Anna'], [r['word'] for r in accepted])
        self.assertEqual(0, accepted[0]['attempt'])
        self.assertEqual(9600 + 2 * 4800, frames)
        self.assertEqual([('Silence', 'quality')], [(r['word'], r['reason']) for r in rejected])
        self.assertEqual([(2, 0), (2, 0), (1, 1)], calls)

    def test_a_decider_that_fails_everything_stops_the_run(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, '_voice', lambda api, jobs, attempt: [None] * len(jobs)), \
                patch.object(known_words, 'BrainBoxSetup'), patch.object(known_words.Chara, 'Apis'), \
                patch.object(known_words.time, 'sleep'):
            with self.assertRaises(RuntimeError):
                known_words.voice_words_alone(Path(folder), [('Anna', 'en-US'), ('Boris', 'en-US')], voices_per_word=2)
            self.assertEqual('', (Path(folder)/'rejected.jsonl').read_text())
            self.assertEqual('', (Path(folder)/'words-alone.jsonl').read_text())

    def test_one_job_that_keeps_failing_is_rejected_and_the_run_goes_on(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)

        def voice(api, jobs, attempt):
            return [None if job['word'] == 'Broken' else tone for job in jobs]

        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, '_voice', voice), \
                patch.object(known_words, 'BrainBoxSetup'), patch.object(known_words.Chara, 'Apis'), \
                patch.object(known_words.time, 'sleep'):
            known_words.voice_words_alone(Path(folder), [('Anna', 'en-US'), ('Broken', 'en-US')], voices_per_word=1)
            accepted = [json.loads(l)['word'] for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines()]
            rejected = [json.loads(l) for l in (Path(folder)/'rejected.jsonl').read_text().splitlines()]
        self.assertEqual(['Anna'], accepted)
        self.assertEqual([('Broken', 'error')], [(r['word'], r['reason']) for r in rejected])

    def test_a_single_job_gets_its_clip(self):
        buffer = io.BytesIO()
        soundfile.write(buffer, 0.3 * np.sin(2 * np.pi * 440 * np.arange(48000) / 48000), 48000, format='WAV', subtype='PCM_16')

        class Api:
            cache = MagicMock()

            def add(self, tasks):
                return 'job-0' if len(tasks) == 1 else [f'job-{i}' for i in range(len(tasks))]

            def join(self, id):
                assert id.startswith('job-'), id
                return 'clip.wav'

        Api.cache.read.return_value = buffer.getvalue()
        clips = known_words._voice(Api(), [dict(id='00000-00', word='Anna', language='en-US', seed=1)], 0)
        self.assertEqual(16000, len(clips[0]))

    def test_jobs_the_decider_failed_are_voiced_again_on_the_next_run(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)
        words = [('Anna', 'en-US'), ('Boris', 'en-US')]
        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, 'BrainBoxSetup'), \
                patch.object(known_words.Chara, 'Apis'), patch.object(known_words.time, 'sleep'):
            with patch.object(known_words, '_voice', lambda api, jobs, attempt: [None if j['word'] == 'Boris' else tone for j in jobs]):
                known_words.voice_words_alone(Path(folder), words, voices_per_word=1)
            with patch.object(known_words, '_voice', lambda api, jobs, attempt: [tone for j in jobs]):
                known_words.voice_words_alone(Path(folder), words, voices_per_word=1)
            accepted = sorted(json.loads(l)['word'] for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines())
        self.assertEqual(['Anna', 'Boris'], accepted)

    def test_a_word_the_decider_always_fails_does_not_stop_the_run_or_its_resume(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)
        words = [('Anna', 'en-US'), ('Broken', 'en-US')]
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(known_words, '_voice', lambda api, jobs, attempt: [None if j['word'] == 'Broken' else tone for j in jobs]), \
                patch.object(known_words, 'BrainBoxSetup'), patch.object(known_words.Chara, 'Apis'), \
                patch.object(known_words.time, 'sleep'):
            known_words.voice_words_alone(Path(folder), words, voices_per_word=5)
            known_words.voice_words_alone(Path(folder), words, voices_per_word=5)
            accepted = [json.loads(l)['word'] for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines()]
            rejected = [json.loads(l) for l in (Path(folder)/'rejected.jsonl').read_text().splitlines()]
        self.assertEqual(['Anna'] * 5, accepted)
        self.assertEqual([('Broken', 'error')] * 5, [(r['word'], r['reason']) for r in rejected])

    def test_a_changed_list_of_words_continues_by_the_words(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)
        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, '_voice', lambda api, jobs, attempt: [tone for j in jobs]), \
                patch.object(known_words, 'BrainBoxSetup'), patch.object(known_words.Chara, 'Apis'), \
                patch.object(known_words.time, 'sleep'):
            known_words.voice_words_alone(Path(folder), [('Anna', 'en-US'), ('Boris', 'en-US')], voices_per_word=2)
            known_words.voice_words_alone(Path(folder), [('Clara', 'en-US'), ('Anna', 'en-US'), ('Boris', 'en-US')], voices_per_word=2)
            rows = [json.loads(l) for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines()]
        self.assertEqual(['Anna', 'Anna', 'Boris', 'Boris', 'Clara', 'Clara'], sorted(r['word'] for r in rows))
        self.assertEqual(6, len({r['id'] for r in rows}))

    def test_a_job_with_an_error_and_then_a_bad_clip_is_voiced_again_on_the_next_run(self):
        tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(9600) / 16000)

        def first(api, jobs, attempt):
            return [tone if j['word'] == 'Anna' else (None if attempt == 0 else np.zeros(16000)) for j in jobs]

        words = [('Anna', 'en-US'), ('Boris', 'en-US')]
        with tempfile.TemporaryDirectory() as folder, patch.object(known_words, 'BrainBoxSetup'), \
                patch.object(known_words.Chara, 'Apis'), patch.object(known_words.time, 'sleep'):
            with patch.object(known_words, '_voice', first):
                known_words.voice_words_alone(Path(folder), words, voices_per_word=1)
            rejected = [json.loads(l) for l in (Path(folder)/'rejected.jsonl').read_text().splitlines()]
            with patch.object(known_words, '_voice', lambda api, jobs, attempt: [tone for j in jobs]):
                known_words.voice_words_alone(Path(folder), words, voices_per_word=1)
            accepted = sorted(json.loads(l)['word'] for l in (Path(folder)/'words-alone.jsonl').read_text().splitlines())
            left = (Path(folder)/'rejected.jsonl').read_text()
        self.assertEqual([('Boris', 'error')], [(r['word'], r['reason']) for r in rejected])
        self.assertEqual(['Anna', 'Boris'], accepted)
        self.assertEqual('', left)

    def test_the_word_gets_silence_around_it(self):
        clip = np.ones(8000, dtype=np.float32)
        result = known_words.padded(clip)
        self.assertEqual(8000 + 2 * 4800, len(result))
        self.assertEqual(0.0, float(np.abs(result[:4800]).max()))
        self.assertEqual(0.0, float(np.abs(result[-4800:]).max()))

    def test_a_good_clip_has_speech_and_no_run_on(self):
        self.assertFalse(known_words.is_good(0.1, 'Anna'))
        self.assertTrue(known_words.is_good(0.6, 'Anna'))
        self.assertFalse(known_words.is_good(4.0, 'Anna'))


class VoicesTestCase(TestCase):
    def test_german_text_gets_a_german_description(self):
        self.assertIn('Stimme', voices.description(7, 'de-DE'))
        self.assertIn('voice', voices.description(7, 'ru-RU'))
        self.assertIn('voice', voices.description(7, 'en-US'))

    def test_same_seed_same_voice(self):
        self.assertEqual(voices.description(3, 'en-US'), voices.description(3, 'en-US'))
        self.assertNotEqual(voices.description(3, 'en-US'), voices.description(4, 'en-US'))
