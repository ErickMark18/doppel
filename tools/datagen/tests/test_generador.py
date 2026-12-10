from collections import Counter
from decimal import Decimal

import pytest

from datagen import identificadores as ids
from datagen.generador import Generador, Lote


def _todo(seed: int, n: int) -> Lote:
    total = Lote()
    for lote in Generador(seed, n).lotes(500):
        for campo in vars(total):
            getattr(total, campo).extend(getattr(lote, campo))
    return total


@pytest.fixture(scope="module")
def datos() -> Lote:
    return _todo(42, 4_000)


def test_determinista() -> None:
    assert _todo(7, 300) == _todo(7, 300)
    assert _todo(7, 300).customers != _todo(8, 300).customers


def test_unicidad_de_claves_naturales(datos: Lote) -> None:
    emails = [c[1] for c in datos.customers]
    dnis = [c[4] for c in datos.customers]
    assert len(set(emails)) == len(emails)
    assert len(set(dnis)) == len(dnis)


def test_dni_con_letra_correcta(datos: Lote) -> None:
    for dni in (c[4] for c in datos.customers):
        if dni[0] in "XYZ":
            assert dni == ids.nie(dni[0], int(dni[1:8]))
        else:
            assert dni == ids.dni(int(dni[:8]))


def test_email_del_pedido_coincide_con_el_cliente(datos: Lote) -> None:
    email = {c[0]: c[1] for c in datos.customers}
    assert all(o[2] == email[o[1]] for o in datos.orders)


def test_total_del_pedido_es_la_suma_de_sus_lineas(datos: Lote) -> None:
    sumas: dict[int, Decimal] = Counter()
    for _, oid, _, cantidad, precio in datos.order_items:
        sumas[oid] += cantidad * precio
    assert all(o[3] == sumas[o[0]] for o in datos.orders)


def test_pagos_por_el_importe_del_pedido(datos: Lote) -> None:
    total = {o[0]: o[3] for o in datos.orders}
    assert len({p[1] for p in datos.payments}) == len(datos.payments)  # 0..1 pago por pedido
    for _, oid, iban, last4, importe in datos.payments:
        assert importe == total[oid]
        assert (iban is None) != (last4 is None)


def test_proporciones(datos: Lote) -> None:
    n = len(datos.customers)
    assert 1.3 < len(datos.addresses) / n < 1.5
    assert 6 < len(datos.orders) / n < 14  # incluye algún «gran cliente»
    assert 0.25 < len(datos.support_tickets) / n < 0.4


def test_casos_limite_presentes() -> None:
    d = _todo(42, 20_000)
    apellidos = [c[3] for c in d.customers]
    assert any(len(a) > 100 for a in apellidos)
    assert any(any(ord(ch) > 0xFFFF for ch in c[2] + c[3]) for c in d.customers)  # emojis
    assert any("+" in c[1] for c in d.customers)
    assert any(c[5] is None and c[6] is None and c[7] is None for c in d.customers)
    assert any(o[3] < 0 for o in d.orders) and any(o[3] == 0 for o in d.orders)
    assert max(Counter(o[1] for o in d.orders).values()) >= 1_000


def test_tickets_con_pii_incrustada(datos: Lote) -> None:
    emails = {c[0]: c[1] for c in datos.customers}
    assert any(emails[t[1]] in t[3] for t in datos.support_tickets)
