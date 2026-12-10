"""Aplicación web de mercado (FastAPI + Jinja2)."""

import os
import re
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, selectinload

from mercado.config import PAGE_SIZE
from mercado.db import get_session
from mercado.models import Customer, Order, OrderItem, SupportTicket
from mercado.validation import dni_valido, iban_valido, telefono_valido

BASE = Path(__file__).parent
VERSION = os.environ.get("MERCADO_VERSION", "dev")

app = FastAPI(title="mercado", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.globals.update(
    version=VERSION,
    entorno=os.environ.get("MERCADO_ENTORNO", "local"),
    dni_valido=dni_valido,
    iban_valido=iban_valido,
    telefono_valido=telefono_valido,
)

SessionDep = Annotated[Session, Depends(get_session)]
PageDep = Annotated[int, Query(ge=1)]

_DNI_O_NIE = re.compile(r"^[XYZ]?\d{7,8}[A-Z]$", re.IGNORECASE)


def _pagina(filas: list, pagina: int) -> tuple[list, bool]:
    """Recorta a PAGE_SIZE y dice si hay página siguiente (se pidió una fila de más)."""
    return filas[:PAGE_SIZE], len(filas) > PAGE_SIZE


@app.get("/", include_in_schema=False)
def inicio() -> RedirectResponse:
    return RedirectResponse("/clientes")


@app.get("/healthz", response_class=PlainTextResponse)
def healthz() -> str:
    """Liveness: el proceso responde."""
    return "ok"


@app.get("/readyz", response_class=PlainTextResponse)
def readyz(session: SessionDep) -> str:
    """Readiness: la base de datos responde."""
    session.execute(text("SELECT 1"))
    return "ok"


@app.get("/clientes", response_class=HTMLResponse)
def clientes(request: Request, session: SessionDep, pagina: PageDep = 1) -> HTMLResponse:
    filas = session.scalars(
        select(Customer).order_by(Customer.id).offset((pagina - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)
    ).all()
    filas, hay_mas = _pagina(list(filas), pagina)
    return templates.TemplateResponse(
        request, "clientes.html", {"clientes": filas, "pagina": pagina, "hay_mas": hay_mas}
    )


@app.get("/clientes/{customer_id}", response_class=HTMLResponse)
def cliente(request: Request, customer_id: int, session: SessionDep) -> HTMLResponse:
    c = session.get(
        Customer,
        customer_id,
        options=[selectinload(Customer.addresses), selectinload(Customer.tickets)],
    )
    if c is None:
        raise HTTPException(404, "Cliente no encontrado")
    pedidos = session.scalars(
        select(Order)
        .where(Order.customer_id == customer_id)
        .options(selectinload(Order.payment))
        .order_by(Order.created_at.desc())
        .limit(50)
    ).all()
    num_pedidos = session.scalar(select(func.count()).where(Order.customer_id == customer_id))
    return templates.TemplateResponse(
        request,
        "cliente.html",
        {"c": c, "pedidos": pedidos, "num_pedidos": num_pedidos},
    )


@app.get("/pedidos", response_class=HTMLResponse)
def pedidos(request: Request, session: SessionDep, pagina: PageDep = 1) -> HTMLResponse:
    filas = session.scalars(
        select(Order)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset((pagina - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    ).all()
    filas, hay_mas = _pagina(list(filas), pagina)
    return templates.TemplateResponse(
        request, "pedidos.html", {"pedidos": filas, "pagina": pagina, "hay_mas": hay_mas}
    )


@app.get("/pedidos/{order_id}", response_class=HTMLResponse)
def pedido(request: Request, order_id: int, session: SessionDep) -> HTMLResponse:
    o = session.get(
        Order,
        order_id,
        options=[
            selectinload(Order.items).selectinload(OrderItem.product),
            selectinload(Order.payment),
            selectinload(Order.customer),
        ],
    )
    if o is None:
        raise HTTPException(404, "Pedido no encontrado")
    return templates.TemplateResponse(request, "pedido.html", {"o": o})


@app.get("/tickets/{ticket_id}", response_class=HTMLResponse)
def ticket(request: Request, ticket_id: int, session: SessionDep) -> HTMLResponse:
    t = session.get(SupportTicket, ticket_id, options=[selectinload(SupportTicket.customer)])
    if t is None:
        raise HTTPException(404, "Ticket no encontrado")
    return templates.TemplateResponse(request, "ticket.html", {"t": t})


@app.get("/buscar", response_class=HTMLResponse)
def buscar(request: Request, session: SessionDep, q: str = "") -> HTMLResponse:
    """Busca clientes por email, DNI/NIE, teléfono o nombre."""
    q = q.strip()
    resultados: list[Customer] = []
    criterio = ""
    if q:
        consulta = select(Customer).order_by(Customer.id).limit(50)
        if "@" in q:
            criterio = "email"
            consulta = consulta.where(func.lower(Customer.email) == q.lower())
        elif _DNI_O_NIE.match(q):
            criterio = "DNI/NIE"
            consulta = consulta.where(Customer.dni == q.upper())
        elif (
            (digitos := re.sub(r"\D", "", q))
            and len(digitos) >= 6
            and len(digitos) == len(re.sub(r"[\s+.-]", "", q))
        ):
            criterio = "teléfono"
            sin_espacios = func.replace(Customer.phone, " ", "")
            consulta = consulta.where(sin_espacios.contains(digitos))
        else:
            criterio = "nombre"
            nombre = Customer.first_name + " " + Customer.last_name
            consulta = consulta.where(nombre.ilike(f"%{q}%"))
        resultados = list(session.scalars(consulta).all())
    return templates.TemplateResponse(
        request, "buscar.html", {"q": q, "resultados": resultados, "criterio": criterio}
    )
