"""Fixtures: SQLite en memoria con un puñado de datos ficticios.

Las pruebas contra PostgreSQL real (migraciones y `alembic check`) las hace CI.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from mercado.db import get_session
from mercado.main import app
from mercado.models import (
    Address,
    Base,
    Customer,
    Order,
    OrderItem,
    Payment,
    Product,
    SupportTicket,
)

T0 = datetime(2026, 3, 29, 1, 30, tzinfo=UTC)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        ana = Customer(
            id=1,
            email="ana.garcia+tienda@ejemplo.es",
            first_name="Ana",
            last_name="García Núñez",
            dni="12345678Z",
            phone="612 345 678",
            birth_date=date(1990, 5, 17),
            gender="F",
            created_at=T0,
        )
        luis = Customer(
            id=2,
            email="luis@ejemplo.es",
            first_name="Luis",
            last_name="Pérez",
            dni="X1234567L",
            phone=None,
            birth_date=None,
            gender=None,
            created_at=T0,
        )
        s.add_all([ana, luis])
        s.add(
            Address(
                id=1,
                customer_id=1,
                street="Calle Mayor 1",
                postal_code="28013",
                city="Madrid",
                province="Madrid",
            )
        )
        s.add(Product(id=1, sku="SKU-000001", name="Taza", price=Decimal("7.50")))
        s.add(
            Order(
                id=1,
                customer_id=1,
                customer_email=ana.email,
                total=Decimal("15.00"),
                status="entregado",
                created_at=T0,
            )
        )
        s.add(OrderItem(id=1, order_id=1, product_id=1, quantity=2, unit_price=Decimal("7.50")))
        s.add(
            Payment(
                id=1,
                order_id=1,
                iban="ES9121000418450200051332",
                card_last4=None,
                amount=Decimal("15.00"),
            )
        )
        s.add(
            SupportTicket(
                id=1,
                customer_id=1,
                subject="Pedido sin llegar",
                body="Llamadme al 612 345 678 o escribid a ana@ejemplo.es",
                created_at=T0,
            )
        )
        s.commit()
        yield s


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
