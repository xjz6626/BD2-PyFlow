import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api_client import APIClient


class SequenceTests(unittest.TestCase):
    def test_new_client_reuses_session_high_water_after_clock_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / 'sequence.sqlite3'
            with patch('api_client.time.time', return_value=100), patch('request_sequence.time.time', return_value=100):
                first = APIClient('k' * 32, 'test-cookie', sequence_store=store)
                values = [first._next_sequence() for _ in range(10)]
            with patch('api_client.time.time', return_value=90), patch('request_sequence.time.time', return_value=90):
                second = APIClient('k' * 32, 'test-cookie', sequence_store=store)
                self.assertGreater(second._next_sequence(), values[-1])

    def test_concurrent_client_allocations_are_unique(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / 'sequence.sqlite3'
            clients = [APIClient('k' * 32, 'test-cookie', sequence_store=store) for _ in range(12)]
            with ThreadPoolExecutor(max_workers=4) as executor:
                values = list(executor.map(lambda client: client._next_sequence(), clients))
            self.assertEqual(len(values), len(set(values)))
