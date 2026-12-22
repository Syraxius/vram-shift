import unittest
from unittest.mock import Mock, patch

from experiment.adaptive_smoke import read_published


class PublishedMarker(unittest.TestCase):
    @patch("experiment.adaptive_smoke.time.sleep")
    def test_replace_in_progress(self, sleep):
        marker = Mock()
        marker.read_bytes.side_effect = [PermissionError(), b"layers"]
        self.assertEqual(read_published(marker), b"layers")
        sleep.assert_called_once()

    @patch("experiment.adaptive_smoke.time.sleep")
    def test_persistent_denial_propagates(self, sleep):
        marker = Mock()
        marker.read_bytes.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            read_published(marker)
        self.assertEqual(sleep.call_count, 5)
        marker.read_bytes.side_effect = FileNotFoundError()
        with self.assertRaises(FileNotFoundError):
            read_published(marker)
        self.assertEqual(sleep.call_count, 5)
