import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app_storage import WarningPreferences, app_data_folder


class WarningPreferencesTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": scratch}))

    def test_missing_preferences_start_disabled(self):
        self.assertEqual(WarningPreferences(False, False), WarningPreferences.load())

    def test_rejects_trailing_data_beyond_previous_read_limit(self):
        path = app_data_folder() / "preferences.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(b'{"breathe": true}'.ljust(1024) + b"trailing data")
        with self.assertRaisesRegex(OSError, "Could not load warning preferences"):
            WarningPreferences.load()

    def test_enabled_and_disabled_values_survive_reload(self):
        for expected in (WarningPreferences(True, False), WarningPreferences(False, True), WarningPreferences()):
            with self.subTest(expected=expected):
                expected.save()
                self.assertEqual(expected, WarningPreferences.load())

    def test_rejects_non_boolean_values_and_saves_replacement(self):
        path = app_data_folder() / "preferences.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"breathe": "false"}', encoding="utf-8")
        with self.assertRaisesRegex(OSError, "Could not load warning preferences"):
            WarningPreferences.load()
        WarningPreferences(False, True).save()
        self.assertEqual(WarningPreferences(False, True), WarningPreferences.load())
