"""Generación de filas para el esquema de mercado (especificación §5.2).

Todo sale de UN generador aleatorio con semilla fija (más la semilla de Faker),
y los clientes se procesan en orden y por lotes: con la misma semilla y la misma
escala, la salida es idéntica byte a byte.

Proporciones por cliente: ~1,4 direcciones, ~8 pedidos (cola larga), ~2,5 líneas
por pedido y ~0,3 tickets de soporte.
"""

import bisect
import itertools
import random
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from faker import Faker

from datagen import identificadores as ids
from datagen.provincias import PROVINCIAS

MADRID = ZoneInfo("Europe/Madrid")
INICIO = datetime(2021, 1, 1, tzinfo=UTC)
FIN = datetime(2026, 12, 1, tzinfo=UTC)
NUM_PRODUCTOS = 5_000

# Probabilidad de que un cliente reciba un caso límite (§5.2: ~0,5 %). Aparte, uno
# de cada 20.000 clientes es un «gran cliente» con miles de pedidos.
P_CASO_LIMITE = 0.005

# Estacionalidad: peso relativo de cada mes (enero = rebajas, nov = Black Friday)
PESO_MES = [1.2, 0.9, 0.9, 0.9, 0.95, 1.0, 1.1, 0.8, 0.95, 1.0, 1.6, 1.8]
# Hora local de los pedidos: poco de madrugada, picos a mediodía y por la noche
PESO_HORA = [2, 1, 1, 1, 1, 1, 2, 4, 6, 7, 8, 9, 11, 11, 9, 8, 8, 8, 9, 11, 13, 14, 11, 6]

ESTADOS = ["entregado", "enviado", "pendiente", "cancelado", "devuelto"]
PESO_ESTADOS = [80, 5, 3, 7, 5]
DOMINIOS = ["gmail.com", "hotmail.com", "yahoo.es", "outlook.es", "telefonica.net", "icloud.com"]

# Cambios de hora en España (UTC): la hora local 02:00–03:00 no existe en marzo
# y se repite en octubre. Son fechas típicas de bugs.
CAMBIOS_HORA = [
    datetime(2023, 3, 26, 1, 0, tzinfo=UTC),
    datetime(2023, 10, 29, 1, 0, tzinfo=UTC),
    datetime(2024, 3, 31, 1, 0, tzinfo=UTC),
    datetime(2024, 10, 27, 1, 0, tzinfo=UTC),
    datetime(2025, 3, 30, 1, 0, tzinfo=UTC),
    datetime(2025, 10, 26, 1, 0, tzinfo=UTC),
]

CASOS_LIMITE = [
    "nombre_unicode",  # tildes, ñ, diéresis y emojis
    "apellido_largo",  # apellidos compuestos de más de 100 caracteres
    "email_alias",  # usuario+alias@dominio
    "nulos",  # nulos en campos «casi obligatorios»
    "importes_raros",  # pedidos de 0 € y devoluciones con importe negativo
    "cambio_hora",  # pedidos en el límite del cambio de horario
]

ASUNTOS = [
    "Pedido sin llegar",
    "Producto defectuoso",
    "Quiero cambiar la dirección de envío",
    "Cobro duplicado",
    "Solicitud de devolución",
    "No puedo acceder a mi cuenta",
    "Factura a nombre de empresa",
    "Consulta sobre garantía",
]

CUERPOS = [
    "Hola, soy {nombre}. El pedido #{pedido} no ha llegado todavía. Llamadme al {telefono} "
    "o escribid a {email}, por favor.",
    "Buenas tardes. Me han cobrado dos veces el pedido #{pedido}. Mi cuenta es {iban}, "
    "comprobadlo y devolvedme el importe.",
    "Necesito la factura a nombre de {nombre}, DNI {dni}. Gracias.",
    "Os escribo de parte de mi pareja, {otro}. Su teléfono es {telefono_otro}; yo estoy en "
    "el {telefono}.",
    "El producto del pedido #{pedido} llegó roto. Adjunto fotos. Mi correo es {email} y mi "
    "móvil {telefono}.",
    "Quiero cambiar la dirección de entrega a {direccion}. Soy {nombre} ({dni}).",
    "No consigo entrar en la web con {email}. ¿Me podéis ayudar?",
    "Consulta general sobre el pedido #{pedido}. Un saludo.",
]

ADJETIVOS = [
    "clásico",
    "premium",
    "ecológico",
    "compacto",
    "XL",
    "básico",
    "pro",
    "infantil",
    "deportivo",
    "artesanal",
    "inalámbrico",
    "reciclado",
    "vintage",
    "mini",
    "doble",
]
NOMBRES_PRODUCTO = [
    "Taza",
    "Camiseta",
    "Mochila",
    "Lámpara",
    "Auriculares",
    "Cuaderno",
    "Botella",
    "Sartén",
    "Zapatillas",
    "Cargador",
    "Cojín",
    "Reloj",
    "Altavoz",
    "Toalla",
    "Paraguas",
    "Silla",
    "Mesa auxiliar",
    "Libro",
    "Juego de mesa",
    "Patinete",
]


@dataclass
class Lote:
    """Filas generadas para un lote de clientes, listas para COPY."""

    customers: list[tuple] = field(default_factory=list)
    addresses: list[tuple] = field(default_factory=list)
    orders: list[tuple] = field(default_factory=list)
    order_items: list[tuple] = field(default_factory=list)
    payments: list[tuple] = field(default_factory=list)
    support_tickets: list[tuple] = field(default_factory=list)


COLUMNAS = {
    "products": ("id", "sku", "name", "price"),
    "customers": (
        "id",
        "email",
        "first_name",
        "last_name",
        "dni",
        "phone",
        "birth_date",
        "gender",
        "created_at",
    ),
    "addresses": ("id", "customer_id", "street", "postal_code", "city", "province"),
    "orders": ("id", "customer_id", "customer_email", "total", "status", "created_at"),
    "order_items": ("id", "order_id", "product_id", "quantity", "unit_price"),
    "payments": ("id", "order_id", "iban", "card_last4", "amount"),
    "support_tickets": ("id", "customer_id", "subject", "body", "created_at"),
}


def _slug(texto: str) -> str:
    """«José Ñúñez» → «josenunez» (para construir emails)."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return "".join(c for c in sin_tildes.lower() if c.isalnum())


def _pesos_acumulados(pesos: list[float]) -> list[float]:
    return list(itertools.accumulate(pesos))


class Generador:
    def __init__(self, seed: int, num_clientes: int) -> None:
        self.rng = random.Random(seed)
        self.fake = Faker("es_ES")
        self.fake.seed_instance(seed)
        self.num_clientes = num_clientes

        self._ids = {t: 0 for t in COLUMNAS}
        self._emails: set[str] = set()
        self._dnis: set[int] = set()
        self._nies: set[int] = set()
        self._municipios: dict[str, str] = {}
        self._provincias_cum = _pesos_acumulados([p[3] for p in PROVINCIAS])
        self._horas_cum = _pesos_acumulados(PESO_HORA)
        self._estados_cum = _pesos_acumulados(PESO_ESTADOS)

        # Productos con popularidad tipo Zipf: unos pocos se venden muchísimo
        self.productos: list[tuple] = []
        for i in range(1, NUM_PRODUCTOS + 1):
            nombre = f"{self.rng.choice(NOMBRES_PRODUCTO)} {self.rng.choice(ADJETIVOS)}"
            precio = Decimal(f"{min(max(self.rng.lognormvariate(3.0, 0.9), 0.99), 2500):.2f}")
            self.productos.append((i, f"SKU-{i:06d}", nombre, precio))
        orden_popularidad = list(range(NUM_PRODUCTOS))
        self.rng.shuffle(orden_popularidad)
        pesos = [0.0] * NUM_PRODUCTOS
        for rango, idx in enumerate(orden_popularidad, start=1):
            pesos[idx] = 1 / rango
        self._productos_cum = _pesos_acumulados(pesos)

        # Unos pocos «grandes clientes» con miles de pedidos
        self._grandes = {
            self.rng.randrange(1, num_clientes + 1) for _ in range(max(1, num_clientes // 20_000))
        }

    # ------------------------------------------------------------------ utilidades

    def _id(self, tabla: str) -> int:
        self._ids[tabla] += 1
        return self._ids[tabla]

    def _elegir(self, acumulados: list[float]) -> int:
        return bisect.bisect(acumulados, self.rng.random() * acumulados[-1])

    def _fecha(self, desde: datetime) -> datetime:
        """Fecha de pedido en [desde, FIN) con estacionalidad mensual y horaria."""
        rango = (FIN - desde).total_seconds()
        while True:
            dia = desde + timedelta(seconds=self.rng.random() * rango)
            if self.rng.random() * max(PESO_MES) <= PESO_MES[dia.month - 1]:
                break
        local = datetime(
            dia.year,
            dia.month,
            dia.day,
            self._elegir(self._horas_cum),
            self.rng.randrange(60),
            self.rng.randrange(60),
            tzinfo=MADRID,
        )
        return local.astimezone(UTC)

    def _dni(self) -> str:
        if self.rng.random() < 0.08:
            while (n := self.rng.randrange(30_000_000)) in self._nies:
                pass
            self._nies.add(n)
            return ids.nie("XYZ"[n // 10_000_000], n % 10_000_000)
        while (n := self.rng.randrange(100_000_000)) in self._dnis:
            pass
        self._dnis.add(n)
        return ids.dni(n)

    def _email(self, nombre: str, apellido: str, alias: bool) -> str:
        n, a = _slug(nombre) or "cliente", _slug(apellido.split()[0]) or "x"
        patrones = [f"{n}.{a}", f"{n}{a}", f"{n[0]}{a}", f"{n}_{a}", f"{a}.{n}"]
        base = self.rng.choice(patrones)
        if self.rng.random() < 0.5:
            base += str(
                self.rng.randrange(1950, 2010)
                if self.rng.random() < 0.5
                else self.rng.randrange(100)
            )
        if alias:
            base += "+" + self.rng.choice(["compras", "tienda", "spam", "mercado", "2024"])
        dominio = self.rng.choice(DOMINIOS)
        email = f"{base}@{dominio}"
        sufijo = 1
        while email in self._emails:
            sufijo += 1
            email = f"{base}{sufijo}@{dominio}"
        self._emails.add(email)
        return email

    def _direccion(self) -> tuple[str, str, str, str]:
        codigo, provincia, capital, _ = PROVINCIAS[self._elegir(self._provincias_cum)]
        if self.rng.random() < 0.55:
            cp, municipio = f"{codigo}0{self.rng.randrange(1, 80):02d}", capital
        else:
            cp = f"{codigo}{self.rng.randrange(100, 1000):03d}"
            # Cada código postal se asocia siempre al mismo municipio inventado
            municipio = self._municipios.setdefault(cp, self.fake.city())
        return self.fake.street_address(), cp, municipio, provincia

    # ------------------------------------------------------------------ generación

    def lotes(self, tamano: int) -> Iterator[Lote]:
        lote = Lote()
        for cid in range(1, self.num_clientes + 1):
            self._cliente(cid, lote)
            if cid % tamano == 0:
                yield lote
                lote = Lote()
        if lote.customers:
            yield lote

    def _cliente(self, cid: int, lote: Lote) -> None:
        rng, fake = self.rng, self.fake
        caso = rng.choice(CASOS_LIMITE) if rng.random() < P_CASO_LIMITE else None
        if cid in self._grandes:
            caso = "gran_cliente"

        genero = rng.choices(["F", "M", "X", None], weights=[49, 49, 1, 1])[0]
        nombre = fake.first_name_female() if genero == "F" else fake.first_name_male()
        apellidos = f"{fake.last_name()} {fake.last_name()}"
        if caso == "nombre_unicode":
            nombre = rng.choice(
                [
                    "Zoë",
                    "Ñuño",
                    "Begoña 🌸",
                    "Ainhoa ✨",
                    "Iñaki",
                    "Àngels",
                    "Joël",
                    "María-José 💃",
                    "Xosé",
                    "Txomin",
                ]
            )
            apellidos = rng.choice(
                ["Núñez Peña", "Muñoz-Ibáñez", "D'Àvila Güell", "Çelik Öztürk", "Ortega 🙂 Ruiz"]
            )
        elif caso == "apellido_largo":
            partes = [fake.last_name() for _ in range(rng.randint(8, 12))]
            apellidos = " y ".join([" ".join(partes[:4]), " de ".join(partes[4:])])
            if len(apellidos) <= 100:
                apellidos += " de la Santísima Trinidad y Todos los Santos"

        alta = INICIO + timedelta(seconds=rng.random() * (FIN - INICIO).total_seconds() * 0.9)
        if caso == "cambio_hora":
            alta = min(alta, CAMBIOS_HORA[0] - timedelta(days=30))
        email = self._email(nombre, apellidos, alias=caso == "email_alias" or rng.random() < 0.03)
        telefono = ids.telefono(rng)
        nacimiento = date(2008, 1, 1) - timedelta(days=rng.randrange(18 * 365, 85 * 365) - 18 * 365)
        if caso == "nulos":
            telefono, nacimiento, genero = None, None, None
        elif rng.random() < 0.04:
            telefono = None
        dni = self._dni()
        lote.customers.append(
            (cid, email, nombre, apellidos, dni, telefono, nacimiento, genero, alta)
        )

        num_dir = rng.choices([1, 2, 3], weights=[68, 25, 7])[0]
        direcciones = []
        for _ in range(num_dir):
            calle, cp, municipio, provincia = self._direccion()
            direcciones.append(f"{calle}, {cp} {municipio}")
            lote.addresses.append((self._id("addresses"), cid, calle, cp, municipio, provincia))

        # Pedidos: cola larga (lognormal) con media ~8
        if caso == "gran_cliente":
            num_pedidos = rng.randint(1_000, 3_000)
        else:
            num_pedidos = int(rng.lognormvariate(1.55, 1.0))
        iban_cliente = ids.iban_es(rng)
        tarjeta = ids.tarjeta(rng)
        pedidos_cliente = []
        for _ in range(num_pedidos):
            pedidos_cliente.append(
                self._pedido(cid, email, alta, caso, iban_cliente, tarjeta, lote)
            )
        if caso == "cambio_hora":
            for instante in rng.sample(CAMBIOS_HORA, 2):
                momento = instante + timedelta(minutes=rng.randrange(-30, 90))
                pedidos_cliente.append(
                    self._pedido(cid, email, alta, None, iban_cliente, tarjeta, lote, momento)
                )

        # Tickets de soporte (~0,3 por cliente) con PII incrustada en el texto
        num_tickets = (rng.random() < 0.25) + (rng.random() < 0.05)
        for _ in range(num_tickets):
            cuerpo = rng.choice(CUERPOS).format(
                nombre=f"{nombre} {apellidos}",
                pedido=rng.choice(pedidos_cliente) if pedidos_cliente else rng.randrange(1, 10**6),
                telefono=telefono or ids.telefono(rng),
                email=email,
                iban=iban_cliente if rng.random() < 0.5 else self._iban_con_espacios(iban_cliente),
                dni=dni,
                otro=fake.name(),
                telefono_otro=ids.telefono(rng),
                direccion=rng.choice(direcciones),
            )
            lote.support_tickets.append(
                (self._id("support_tickets"), cid, rng.choice(ASUNTOS), cuerpo, self._fecha(alta))
            )

    @staticmethod
    def _iban_con_espacios(iban: str) -> str:
        return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))

    def _pedido(
        self,
        cid: int,
        email: str,
        alta: datetime,
        caso: str | None,
        iban: str,
        tarjeta: str,
        lote: Lote,
        momento: datetime | None = None,
    ) -> int:
        rng = self.rng
        oid = self._id("orders")
        estado = ESTADOS[self._elegir(self._estados_cum)]
        signo, gratis = 1, False
        if caso == "importes_raros" and rng.random() < 0.5:
            if rng.random() < 0.5:
                estado, signo = "reembolso", -1
            else:
                gratis = True
        total = Decimal("0.00")
        for _ in range(1 + min(int(rng.expovariate(1 / 1.5)), 30)):
            producto = self.productos[self._elegir(self._productos_cum)]
            cantidad = signo * rng.choices([1, 2, 3, 4, 5], weights=[70, 18, 6, 3, 3])[0]
            precio = Decimal("0.00") if gratis else producto[3]
            total += precio * cantidad
            lote.order_items.append((self._id("order_items"), oid, producto[0], cantidad, precio))
        creado = momento or self._fecha(alta)
        lote.orders.append((oid, cid, email, total, estado, creado))
        if estado != "cancelado" and rng.random() < 0.97:
            if rng.random() < 0.65:
                lote.payments.append((self._id("payments"), oid, None, tarjeta[-4:], total))
            else:
                lote.payments.append((self._id("payments"), oid, iban, None, total))
        return oid
