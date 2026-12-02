from __future__ import annotations

import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from qa_runner.app import RunnerApplication, make_handler
from qa_runner.config import Settings
from qa_runner.server import create_tls_context


@unittest.skipUnless(shutil.which("openssl"), "openssl is required for local TLS integration test")
class TlsIntegrationTests(unittest.TestCase):
    def test_https_requires_certificate_trust_and_uses_tls_12_minimum(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cert_file = root / "test.crt"
            key_file = root / "test.key"
            subprocess.run(
                [
                    "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key_file), "-out", str(cert_file), "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            server_context = create_tls_context(cert_file, key_file)
            self.assertEqual(server_context.minimum_version, ssl.TLSVersion.TLSv1_2)

            settings = Settings(
                token="z" * 64,
                evidence_dir=root / "evidence",
                upload_dir=root / "uploads",
                lock_file=root / "run" / "adb.lock",
            )
            app = RunnerApplication(settings, EmptyAdb())
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            server.daemon_threads = True
            server.socket = server_context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"https://127.0.0.1:{server.server_address[1]}/health"
            try:
                with self.assertRaises(urllib.error.URLError):
                    urllib.request.urlopen(url, timeout=3)
                client_context = ssl.create_default_context()
                client_context.load_verify_locations(cafile=str(cert_file))
                with urllib.request.urlopen(url, context=client_context, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(b'"status": "ok"', response.read())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class EmptyAdb:
    def devices(self):
        return []


if __name__ == "__main__":
    unittest.main()
