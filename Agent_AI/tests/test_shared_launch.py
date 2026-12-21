"""Shared entry point stays separate from personal state and external accounts."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('shared_launch', ROOT / 'launch.py')
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


class SharedLaunchTests(unittest.TestCase):
    def test_preview_is_loopback_and_serves_only_preview_directory(self):
        class Server:
            server_port = 32100
            def __init__(self, address, handler):
                self.address = address
                self.directory = handler.keywords['directory']
                self.served = False
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def serve_forever(self):
                self.served = True
        server = None
        def factory(address, handler):
            nonlocal server
            server = Server(address, handler)
            return server
        with patch.object(launch, 'ThreadingHTTPServer', factory), patch.object(launch.webbrowser, 'open') as browser:
            self.assertEqual(launch.preview(browser=False), 0)
        self.assertEqual(server.address, ('127.0.0.1', 0))
        self.assertEqual(Path(server.directory), ROOT / 'preview')
        self.assertTrue(server.served)
        browser.assert_not_called()

    def test_missing_preview_does_not_start_a_server(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(launch, 'ROOT', Path(tmp)), \
                patch.object(launch, 'ThreadingHTTPServer') as server:
            with self.assertRaises(ValueError):
                launch.preview(browser=False)
            server.assert_not_called()

    def test_html_assets_are_complete_without_personal_models(self):
        import json
        gallery = ROOT / 'preview'
        data = json.loads((gallery / 'creatures.json').read_text())
        self.assertEqual(len(data), 9)
        for creature in data:
            self.assertEqual(len(creature['looks']), 4)
            for role in ('looks', 'otherLooks', 'regionViews', 'motion'):
                for asset in creature[role]:
                    path = gallery / asset['src']
                    self.assertTrue(path.resolve().is_relative_to(gallery.resolve()))
                    self.assertTrue(path.is_file())


if __name__ == '__main__':
    unittest.main()
