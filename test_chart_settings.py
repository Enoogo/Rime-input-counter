"""Run with python -m unittest test_chart_settings. Uses only temporary files."""
import http.client
import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import chart_settings as settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.path = root / 'settings.yaml'
        paths = patch.multiple(settings, ROOT=root, CONFIG=self.path, TOKEN=root / '.chart-token')
        paths.start()
        self.addCleanup(paths.stop)
        self.values = {k: v if k in settings.CHOICES else json.loads(v)
                       for k, v in settings.FIELDS.items()}

    def test_legacy_and_conflict(self):
        self.path.write_bytes(b'# keep\r\nkeylog_timestamp: false  # keep\r\nother: 42\r\n')
        self.values.update(keylog_timestamp=False, minute_keys=-1, day_words=42)
        _, revision = settings.read_config()
        source, new = settings.update(self.values, revision)
        self.assertIn('keylog_timestamp: false  # keep\r\nother: 42', source)
        self.assertIn('day_words: 42', source)
        self.assertIn('minute_keys: -1', source)
        self.assertNotEqual(revision, new)
        with self.assertRaises(FileExistsError):
            settings.update(self.values, revision)
        self.assertEqual(settings.read_config(), (source, new))

    def test_validation(self):
        for key, value in [('day_width', 366), ('minute_width', 0), ('weekday', 0),
                           ('minute_words', -2), ('histogram_width', -1), ('width_step', True),
                           ('day_metric', 'bad'), ('axis_top', 'bad'), ('other', 0)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                settings.update(dict(self.values, **{key: value}), settings.read_config()[1])
        self.assertFalse(self.path.exists())

    def test_http(self):
        server = settings.SettingsServer(('127.0.0.1', 0), settings.Handler)
        server.key = settings.token()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        with self.assertRaises(OSError):
            settings.SettingsServer(server.server_address, settings.Handler)

        def send(origin='null', key=server.key, body=None):
            with closing(http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)) as c:
                c.request('POST' if body else 'GET', '/settings', body,
                          {'Content-Type': 'application/json', 'Origin': origin, 'X-Chart-Token': key})
                res = c.getresponse()
                return res.status, res.read()

        self.assertEqual(send(key='bad')[0], 403)
        self.assertEqual(send(origin='https://example.com')[0], 403)
        status, body = send()
        self.assertEqual(status, 200)
        payload = json.dumps({'values': self.values, 'revision': json.loads(body)['revision']})
        self.assertEqual(send(body=payload)[0], 200)
        self.assertTrue(self.path.is_file())
        self.path.write_bytes(b'# external edit\n')
        self.assertEqual(send(body=payload)[0], 409)
        self.assertEqual(self.path.read_bytes(), b'# external edit\n')


if __name__ == '__main__':
    unittest.main()
