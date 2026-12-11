import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from doppel_anon.determinism import FeistelPermutation, HmacKeyError, Seeder, resolve_unique


def test_misma_entrada_misma_salida(seeder: Seeder) -> None:
    assert seeder.digest("email", "ana@x.es") == Seeder(seeder._key).digest("email", "ana@x.es")


def test_dominio_y_clave_cambian_la_salida(seeder: Seeder, otro_seeder: Seeder) -> None:
    base = seeder.digest("email", "ana@x.es")
    assert base != seeder.digest("otro", "ana@x.es")
    assert base != otro_seeder.digest("email", "ana@x.es")


def test_separador_evita_ambiguedad(seeder: Seeder) -> None:
    assert seeder.digest("ab", "c") != seeder.digest("a", "bc")


def test_clave_corta_rechazada() -> None:
    with pytest.raises(HmacKeyError):
        Seeder(b"corta")


def test_clave_desde_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOPPEL_HMAC_KEY", raising=False)
    with pytest.raises(HmacKeyError):
        Seeder.from_env("DOPPEL_HMAC_KEY")
    monkeypatch.setenv("DOPPEL_HMAC_KEY", "x" * 32)
    assert Seeder.from_env("DOPPEL_HMAC_KEY")


def test_feistel_es_biyeccion(seeder: Seeder) -> None:
    for n in (2, 10, 1000, 4097):
        p = FeistelPermutation(seeder, "t", n)
        assert sorted(p(x) for x in range(n)) == list(range(n))


@settings(max_examples=200)
@given(st.integers(min_value=0, max_value=99_999_999))
def test_feistel_en_rango(x: int) -> None:
    p = FeistelPermutation(Seeder(b"k" * 32), "dni", 100_000_000)
    assert 0 <= p(x) < 100_000_000


def test_resolve_unique_independiente_del_orden(seeder: Seeder) -> None:
    def gen(clave: str, intento: int) -> str:
        return f"{int(clave) % 5}-{intento}" if intento else str(int(clave) % 5)

    claves = [str(i) for i in range(20)]
    a = resolve_unique(seeder, "d", claves, gen)
    b = resolve_unique(seeder, "d", list(reversed(claves)), gen)
    assert a == b
    salida = {c: gen(c, a.get(c, 0)) for c in claves}
    assert len(set(salida.values())) == len(claves)


def test_resolve_evita_originales(seeder: Seeder) -> None:
    def gen(clave: str, intento: int) -> str:
        return f"{clave}-{intento}"

    salidas: dict[str, str | None] = {}
    exc = resolve_unique(seeder, "d", ["a", "b"], gen, unique=False, avoid={"a-0"}, outputs=salidas)
    assert exc == {"a": 1} and salidas == {"a": "a-1", "b": "b-0"}
