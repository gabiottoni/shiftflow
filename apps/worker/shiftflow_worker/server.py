"""Servidor HTTP mínimo do motor, para rodar no Render (plano grátis).

O plano grátis "dorme" quando fica sem acesso. O app web chama POST /run logo
depois de pedir uma escala: isso acorda o servidor, que esvazia a fila.
Enquanto acordado, ele também confere a fila a cada 20 segundos.

Endpoints:
    GET  /health  -> 200 ok
    POST /run     -> 202, processa a fila em segundo plano
"""

from __future__ import annotations

import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

from .worker import process_one

log = logging.getLogger("shiftflow.server")
_lock = threading.Lock()


def drain_queue() -> int:
    """Processa gerações até a fila esvaziar. Só uma execução por vez."""
    if not _lock.acquire(blocking=False):
        return 0
    n = 0
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=15) as conn:
            while process_one(conn, float(os.environ.get("SOLVER_TIME_LIMIT", "60"))):
                n += 1
    except Exception:  # erro de conexão: registra e tenta na próxima chamada
        log.exception("falha ao processar a fila")
    finally:
        _lock.release()
    return n


def _background_loop() -> None:
    while True:
        drain_queue()
        time.sleep(20)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes = b"") -> None:
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("", "/health"):
            self._send(200, b"ok")
        else:
            self._send(404, b"not found")

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/run":
            threading.Thread(target=drain_queue, daemon=True).start()
            self._send(202, b"accepted")
        else:
            self._send(404, b"not found")

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s %s", self.address_string(), fmt % args)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("Defina DATABASE_URL")
    threading.Thread(target=_background_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    log.info("motor ShiftFlow ouvindo na porta %s", port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
