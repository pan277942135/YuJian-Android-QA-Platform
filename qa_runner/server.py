"""TLS-only production server entry point."""

from __future__ import annotations

import logging
import logging.handlers
import ssl
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

from .app import RunnerApplication, make_handler
from .config import Settings


class RunnerHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32


def configure_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = __import__("time").gmtime
    file_handler = logging.handlers.RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)


def create_server(settings: Settings) -> RunnerHTTPServer:
    settings.validate_production()
    context = create_tls_context(settings.cert_file, settings.key_file)

    app = RunnerApplication(settings)
    server = RunnerHTTPServer((settings.bind_addr, settings.port), make_handler(app))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def create_tls_context(cert_file: Path, key_file: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_COMPRESSION
    context.set_alpn_protocols(["http/1.1"])
    context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    return context


def main() -> int:
    try:
        settings = Settings.from_env()
        configure_logging(settings.log_file)
        server = create_server(settings)
    except (ValueError, OSError, ssl.SSLError) as exc:
        logging.getLogger("qa_runner").error("startup failed: %s", exc)
        return 2

    logging.getLogger("qa_runner").info("starting HTTPS listener addr=%s port=%s", settings.bind_addr, settings.port)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
