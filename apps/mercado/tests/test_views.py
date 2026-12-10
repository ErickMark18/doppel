from fastapi.testclient import TestClient

from mercado.config import database_url


def test_salud(client: TestClient) -> None:
    assert client.get("/healthz").text == "ok"
    assert client.get("/readyz").text == "ok"


def test_inicio_redirige(client: TestClient) -> None:
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/clientes"


def test_listado_clientes(client: TestClient) -> None:
    r = client.get("/clientes")
    assert r.status_code == 200
    assert "Ana García Núñez" in r.text and "Luis Pérez" in r.text


def test_ficha_cliente_valida_identificadores(client: TestClient) -> None:
    r = client.get("/clientes/1")
    assert r.status_code == 200
    assert "12345678Z" in r.text and "✔" in r.text
    assert "Calle Mayor 1" in r.text and "Pedido sin llegar" in r.text


def test_ficha_cliente_con_nulos(client: TestClient) -> None:
    r = client.get("/clientes/2")
    assert r.status_code == 200 and "Sin pedidos." in r.text


def test_cliente_inexistente(client: TestClient) -> None:
    assert client.get("/clientes/999").status_code == 404


def test_pedidos(client: TestClient) -> None:
    assert "#1" in client.get("/pedidos").text
    r = client.get("/pedidos/1")
    assert r.status_code == 200
    assert "coincide con el cliente" in r.text and "15.00" in r.text


def test_ticket(client: TestClient) -> None:
    r = client.get("/tickets/1")
    assert r.status_code == 200 and "612 345 678" in r.text


def test_buscar(client: TestClient) -> None:
    assert "Ana García" in client.get("/buscar", params={"q": "ANA.GARCIA+tienda@ejemplo.es"}).text
    assert "Luis Pérez" in client.get("/buscar", params={"q": "x1234567l"}).text
    assert "Ana García" in client.get("/buscar", params={"q": "612345678"}).text
    assert "Luis Pérez" in client.get("/buscar", params={"q": "luis p"}).text
    assert "0 resultados" in client.get("/buscar", params={"q": "nadie"}).text


def test_paginacion_rechaza_pagina_cero(client: TestClient) -> None:
    assert client.get("/clientes", params={"pagina": 0}).status_code == 422


def test_database_url_admite_formato_cnpg(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:x@db-rw.prod-sim:5432/app")
    assert database_url() == "postgresql+psycopg://app:x@db-rw.prod-sim:5432/app"
