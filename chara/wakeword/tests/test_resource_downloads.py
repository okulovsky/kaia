"""Interrupted bodies resume from durable bytes rather than restarting a resource download."""

import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from brainbox.deciders.voice_analysis.wakeword_training.runtime.downloads import download_http
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources import ResourceInstaller


def response(status, chunks=(), headers=None, error=None):
    result = Mock(status_code=status, headers=headers or {})
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(str(status), response=result)

    def body(_):
        yield from chunks
        if error:
            raise error

    result.iter_content.side_effect = body
    return result


class ResourceDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.partial = self.root / "archive.partial"
        self.spec = {"id": "archive", "source": "https://example.org/archive", "sha256": hashlib.sha256(b"abcdef").hexdigest()}
        self.sleep = self.enterContext(patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.downloads.time.sleep"))

    def test_interrupted_body_is_resumed_and_verified_before_publication(self):
        first = response(200, [b"abc"], {"Content-Length": "6"}, requests.exceptions.ChunkedEncodingError("connection broken"))
        second = response(206, [b"def"], {"Content-Length": "3", "Content-Range": "bytes 3-5/6"})
        installer = ResourceInstaller(self.root)
        with patch("requests.get", side_effect=[first, second]) as get:
            path, checksum = installer._download(self.spec, self.root)
        self.assertEqual(path.read_bytes(), b"abcdef")
        self.assertEqual(checksum, self.spec["sha256"])
        self.assertEqual(get.call_args_list[1].kwargs["headers"]["Range"], "bytes=3-")
        self.assertFalse(self.partial.exists())
        self.assertTrue((self.root / "download.json").exists())
        self.sleep.assert_called_once_with(2)

    def test_existing_partial_survives_between_install_attempts(self):
        self.partial.write_bytes(b"abc")
        with patch("requests.get", return_value=response(206, [b"def"], {"Content-Range": "bytes 3-5/6", "Content-Length": "3"})) as get:
            download_http(self.spec["source"], self.partial, "fixture")
        self.assertEqual(self.partial.read_bytes(), b"abcdef")
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=3-")

    def test_server_ignoring_range_restarts_without_duplicating_the_prefix(self):
        self.partial.write_bytes(b"abc")
        with patch("requests.get", return_value=response(200, [b"abcdef"], {"Content-Length": "6"})):
            download_http(self.spec["source"], self.partial, "fixture")
        self.assertEqual(self.partial.read_bytes(), b"abcdef")

    def test_clean_early_eof_is_retried(self):
        with patch("requests.get", side_effect=[response(200, [b"abc"], {"Content-Length": "6"}), response(206, [b"def"], {"Content-Range": "bytes 3-5/6", "Content-Length": "3"})]):
            download_http(self.spec["source"], self.partial, "fixture")
        self.assertEqual(self.partial.read_bytes(), b"abcdef")

    def test_exhausted_retries_preserve_partial_and_do_not_publish_a_target(self):
        self.partial.write_bytes(b"abc")
        with patch("requests.get", side_effect=requests.ConnectionError("offline")) as get:
            with self.assertRaisesRegex(RuntimeError, "3 bytes remain"):
                ResourceInstaller(self.root)._download(self.spec, self.root)
        self.assertEqual(get.call_count, 5)
        self.assertEqual(self.partial.read_bytes(), b"abc")
        self.assertFalse((self.root / "archive").exists())
        self.assertFalse((self.root / "download.json").exists())

    def test_incorrect_range_does_not_append_to_the_partial(self):
        self.partial.write_bytes(b"abc")
        with patch("requests.get", return_value=response(206, [b"ef"], {"Content-Range": "bytes 4-5/6"})):
            with self.assertRaisesRegex(ValueError, "invalid HTTP range"):
                download_http(self.spec["source"], self.partial, "fixture")
        self.assertEqual(self.partial.read_bytes(), b"abc")

    def test_fully_saved_partial_is_verified_after_416(self):
        self.partial.write_bytes(b"abcdef")
        with patch("requests.get", return_value=response(416, headers={"Content-Range": "bytes */6"})):
            path, checksum = ResourceInstaller(self.root)._download(self.spec, self.root)
        self.assertEqual(path.read_bytes(), b"abcdef")
        self.assertEqual(checksum, self.spec["sha256"])

    def test_permanent_http_error_is_not_retried(self):
        with patch("requests.get", return_value=response(404)) as get:
            with self.assertRaises(requests.HTTPError):
                download_http(self.spec["source"], self.partial, "fixture")
        self.assertEqual(get.call_count, 1)
        self.sleep.assert_not_called()

    def test_disk_space_check_accounts_for_saved_resource_bytes(self):
        spec = {**self.spec, "kind": "model", "revision": "test"}
        installer = ResourceInstaller(self.root)
        folder = self.root / hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
        folder.mkdir()
        (folder / "archive.partial").write_bytes(b"0" * (2 * 1024**2))
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=9 * 1024**2)):
            installer.check_space([spec])

    def test_acav_resume_checks_remaining_space_and_uses_the_same_downloader(self):
        from brainbox.deciders.voice_analysis.wakeword_training.app.installer import WakewordTrainingInstaller

        source = self.root / "source.npy.partial"
        source.write_bytes(b"abc")
        installer = WakewordTrainingInstaller(self.root)
        with (
            patch("shutil.disk_usage", return_value=SimpleNamespace(free=21 * 1024**3 - 3)),
            patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.downloads.download_http", side_effect=lambda url, path, label: path.write_bytes(b"abcdef")) as download,
        ):
            self.assertEqual(installer._download_source(self.root, self.spec), source)
        download.assert_called_once_with(self.spec["source"], source, "ACAV")

    def test_real_http_connection_break_is_resumed_without_losing_the_saved_prefix(self):
        payload = b"test-data" * 250000
        ranges = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requested_range = self.headers.get("Range")
                ranges.append(requested_range)
                start = int(requested_range[6:-1]) if requested_range else 0
                self.send_response(206 if requested_range else 200)
                self.send_header("Content-Length", str(len(payload) - start))
                if requested_range:
                    self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
                self.end_headers()
                if not requested_range:
                    # The client writes one complete 1 MiB chunk, then sees an incomplete body.
                    self.wfile.write(payload[:1024**2 + 128])
                else:
                    self.wfile.write(payload[start:])
                self.wfile.flush()
                self.close_connection = True

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            spec = {"id": "archive", "source": f"http://127.0.0.1:{server.server_port}/archive", "sha256": hashlib.sha256(payload).hexdigest()}
            path, checksum = ResourceInstaller(self.root)._download(spec, self.root)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertEqual(ranges, [None, "bytes=1048576-"])
        self.assertEqual(path.read_bytes(), payload)
        self.assertEqual(checksum, spec["sha256"])


if __name__ == "__main__":
    unittest.main()
