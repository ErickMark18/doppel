import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from preview_probe import cli


class _Servidor(BaseHTTPRequestHandler):
    peticiones: list[tuple[str, str, str, bytes]] = []
    fallos_restantes = 2

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/readyz":
            if _Servidor.fallos_restantes > 0:
                _Servidor.fallos_restantes -= 1
                self.send_response(503)
            else:
                self.send_response(200)
            self.end_headers()
            _Servidor.peticiones.append(("GET", self.path, self.headers["Host"], b""))
            return
        respuesta = {
            "/repos/o/r/pulls/7": {"created_at": "2026-12-10T10:00:00Z"},
            "/repos/o/r/commits/abc": {"commit": {"committer": {"date": "2026-12-10T09:00:00Z"}}},
            "/repos/o/r/commits/def": {"commit": {"committer": {"date": "2026-12-10T11:00:00Z"}}},
        }[self.path]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(respuesta).encode())

    def do_PUT(self) -> None:
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        _Servidor.peticiones.append(("PUT", self.path, "", cuerpo))
        self.send_response(200)
        self.end_headers()


@pytest.fixture
def servidor(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Servidor)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(cli, "API", base)
    _Servidor.peticiones = []
    _Servidor.fallos_restantes = 2
    yield base
    srv.shutdown()


def test_referencia_es_la_apertura_del_pr_si_el_commit_es_anterior(servidor) -> None:
    assert cli.instante_referencia("o/r", "7", "abc") == datetime(2026, 12, 10, 10, tzinfo=UTC)


def test_referencia_es_el_commit_si_es_posterior(servidor) -> None:
    assert cli.instante_referencia("o/r", "7", "def") == datetime(2026, 12, 10, 11, tzinfo=UTC)


def test_espera_hasta_200_con_la_cabecera_host(servidor) -> None:
    cli.esperar_200(f"{servidor}/readyz", "pr-7.preview.example", timeout=10, intervalo=0.01)
    assert _Servidor.peticiones[-1][2] == "pr-7.preview.example"


def test_timeout(servidor) -> None:
    _Servidor.fallos_restantes = 10**6
    with pytest.raises(TimeoutError):
        cli.esperar_200(f"{servidor}/readyz", "h", timeout=0.05, intervalo=0.01)


def test_publica_en_el_grupo_del_pr(servidor) -> None:
    cli.publicar(servidor, "7", cli.cuerpo_metricas(42.0, "abcdef1234567890", "empty", 1.0))
    metodo, ruta, _, cuerpo = _Servidor.peticiones[-1]
    assert (metodo, ruta) == ("PUT", "/metrics/job/doppel_preview/pr/7")
    assert (
        'doppel_preview_ready_seconds{technique="empty",sha="abcdef123456"} 42.0' in cuerpo.decode()
    )


def test_main_nunca_falla(monkeypatch, servidor) -> None:
    for k, v in {
        "PR_NUMBER": "7",
        "HEAD_SHA": "abc",
        "GITHUB_REPOSITORY": "o/r",
        "PREVIEW_HOST": "h",
        "PREVIEW_URL": "http://127.0.0.1:9/readyz",
        "PROBE_TIMEOUT_SECONDS": "0.1",
    }.items():
        monkeypatch.setenv(k, v)
    assert cli.main() == 0


def test_main_completo(monkeypatch, servidor, capsys) -> None:
    for k, v in {
        "PR_NUMBER": "7",
        "HEAD_SHA": "abc",
        "GITHUB_REPOSITORY": "o/r",
        "PREVIEW_HOST": "pr-7",
        "PREVIEW_URL": f"{servidor}/readyz",
        "PUSHGATEWAY_URL": servidor,
        "PROBE_TIMEOUT_SECONDS": "10",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    assert cli.main() == 0
    assert "metrica_publicada" in capsys.readouterr().out
