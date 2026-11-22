from unittest import TestCase
from foundation_kaia.brainbox_utils.models.installer import Installer, LoadedModel
from foundation_kaia.brainbox_utils.models.storages import UniqueModelStorage, MultiModelStorage


class CountingInstaller(Installer[str]):
    def __init__(self, installed: bool):
        super().__init__('/nonexistent')
        self.installed = installed
        self.loads = []

    def is_installed(self) -> bool:
        return self.installed

    def is_model_installed(self, model: str) -> bool:
        return True

    def load_model(self, model: str | None) -> LoadedModel[str]:
        self.loads.append(model)
        return LoadedModel(model, None, object())


class UniqueModelStorageTestCase(TestCase):
    def test_installed_model_is_loaded_once(self):
        installer = CountingInstaller(installed=True)
        storage = UniqueModelStorage(installer)
        first = storage.get_model_data(None)
        second = storage.get_model_data(None)
        self.assertIs(first, second)
        self.assertEqual([None], installer.loads)

    def test_not_installed_model_is_loaded_on_first_use(self):
        installer = CountingInstaller(installed=False)
        storage = UniqueModelStorage(installer)
        self.assertEqual([], installer.loads)
        storage.get_model_data(None)
        storage.get_model_data(None)
        self.assertEqual([None], installer.loads)

    def test_named_model_is_rejected(self):
        storage = UniqueModelStorage(CountingInstaller(installed=False))
        with self.assertRaises(ValueError):
            storage.get_model_data('other')


class MultiModelStorageTestCase(TestCase):
    def test_first_request_returns_the_model(self):
        installer = CountingInstaller(installed=True)
        storage = MultiModelStorage(installer)
        loaded = storage.get_model_data('a')
        self.assertIsNotNone(loaded)
        self.assertEqual('a', loaded.name)
        self.assertIs(loaded, storage.get_model_data('a'))
        self.assertEqual(['a'], installer.loads)

    def test_default_model_is_preloaded_once(self):
        installer = CountingInstaller(installed=True)
        storage = MultiModelStorage(installer, default_model='a')
        self.assertIs(storage.get_model_data(None), storage.get_model_data('a'))
        self.assertEqual(['a'], installer.loads)
