import pytest

from doppel_anon.determinism import Seeder

CLAVE = b"clave-de-pruebas-0123456789"


@pytest.fixture
def seeder() -> Seeder:
    return Seeder(CLAVE)


@pytest.fixture
def otro_seeder() -> Seeder:
    return Seeder(b"otra-clave-distinta-9876543210")
