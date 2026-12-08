import random
import tempfile
from pathlib import Path
from unittest import TestCase
from chara.nlu.nemotron_tuning import common, compare, export, manifest, metrics, words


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
