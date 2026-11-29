from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from django.test import SimpleTestCase

from algorithms.services.model_cache import ModelCache


class ModelCacheTests(SimpleTestCase):
    def setUp(self):
        self.cache = ModelCache()
        self.version = SimpleNamespace(
            pk=uuid4(), algorithm=SimpleNamespace(key="lstm_ae"),
            architecture_params={"hidden_size": 2, "num_layers": 1},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            weights=SimpleNamespace(pk=uuid4(), file=SimpleNamespace(name="device/model.bin"), size_bytes=100),
        )

    def test_concurrent_first_use_loads_one_shared_runtime(self):
        start = Barrier(8)
        loader = Mock(return_value=object())

        def get(_):
            start.wait(timeout=10)
            return self.cache.get(self.version, loader=loader)

        with ThreadPoolExecutor(max_workers=8) as executor:
            entries = list(executor.map(get, range(8)))
        loader.assert_called_once_with(self.version)
        self.assertTrue(all(entry is entries[0] for entry in entries))

    def test_metadata_order_does_not_reload_but_architecture_inputs_or_weights_changes_do(self):
        loader = Mock(side_effect=lambda version: object())
        first = self.cache.get(self.version, loader=loader)
        same = deepcopy(self.version)
        same.architecture_params = dict(reversed(list(same.architecture_params.items())))
        self.assertIs(self.cache.get(same, loader=loader), first)
        for field in ("architecture", "features", "weights", "path", "size", "algorithm"):
            changed = deepcopy(self.version)
            if field == "architecture":
                changed.architecture_params["hidden_size"] = 3
            elif field == "features":
                changed.input_spec["features"] = ["pressure_kpa"]
            elif field == "weights":
                changed.weights.pk = uuid4()
            elif field == "path":
                changed.weights.file.name = "device/other.bin"
            elif field == "size":
                changed.weights.size_bytes += 1
            else:
                changed.algorithm.key = "transad"
            with self.subTest(field=field):
                self.assertIsNot(self.cache.get(changed, loader=loader), first)
        self.assertEqual(loader.call_count, 7)

    def test_failed_load_can_be_retried_and_clear_releases_cached_entries(self):
        loader = Mock(side_effect=[ValueError("Unavailable weights"), object(), object()])
        with self.assertRaisesMessage(ValueError, "Unavailable weights"):
            self.cache.get(self.version, loader=loader)
        entry = self.cache.get(self.version, loader=loader)
        self.assertIs(self.cache.get(self.version, loader=loader), entry)
        self.cache.clear()
        self.assertIsNot(self.cache.get(self.version, loader=loader), entry)
        self.assertEqual(loader.call_count, 3)
