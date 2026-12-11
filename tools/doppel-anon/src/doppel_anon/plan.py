"""Plan de anonimización: de la política a una función por columna.

El pipeline (segunda mitad de F4) leerá cada tabla con COPY y aplicará
`TablePlan.transform_row` a cada fila. Este módulo no sabe nada de PostgreSQL.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from doppel_anon.determinism import Seeder, resolve_unique
from doppel_anon.policy import ColumnRule, Policy
from doppel_anon.transforms import REGISTRY, SCRUB_DEFAULTS, Transform
from doppel_anon.transforms.scrub import ENTIDADES, ScrubParams, ScrubText


class PlanError(Exception):
    """La política no encaja con el esquema real de la base de datos."""


class _Unico(Transform):
    """Envuelve una transformación con las excepciones de unicidad resueltas."""

    def __init__(self, interna: Transform) -> None:
        super().__init__(interna.params, interna.domain, interna.seeder)
        self.interna = interna
        self.intentos: dict[str, int] = {}
        self.name = interna.name  # type: ignore[misc]

    def key(self, value: str) -> str:
        return self.interna.key(value)

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        intento = self.intentos.get(value, 0) if attempt == 0 else attempt
        return self.interna.generate(value, intento, row_key)


@dataclass
class TablePlan:
    table: str
    columns: list[str]
    transforms: list[Transform]
    row_key_index: int | None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Solo se recorren las columnas que cambian: las demás se copian tal cual
        self._activas = [(i, t) for i, t in enumerate(self.transforms) if t.name != "keep"]

    @property
    def passthrough(self) -> bool:
        """True si todas las columnas se conservan (se puede copiar sin transformar)."""
        return not self._activas

    def transform_row(self, row: Sequence[str | None]) -> list[str | None]:
        if len(row) != len(self.transforms):
            raise ValueError(
                f"{self.table}: la fila tiene {len(row)} columnas y el plan {len(self.transforms)}"
            )
        clave = row[self.row_key_index] if self.row_key_index is not None else None
        salida = list(row)
        for i, t in self._activas:
            try:
                salida[i] = t(row[i], clave)
            except ValueError as exc:
                raise ValueError(f"{self.columns[i]}: {exc}") from exc
        return salida


class Anonymizer:
    def __init__(self, policy: Policy, seeder: Seeder) -> None:
        self.policy = policy
        self.seeder = seeder
        self._dominios: dict[str, Transform] = {}
        self._columnas: dict[tuple[str, str], Transform] = {}

    # ------------------------------------------------------------- construcción

    def _crear(
        self, nombre: str, params: dict[str, object], dominio: str, unico: bool
    ) -> Transform:
        tipo = REGISTRY[nombre]
        t = tipo(tipo.Params.model_validate(params), dominio, self.seeder)
        if isinstance(t, ScrubText):
            p = t.params
            assert isinstance(p, ScrubParams)
            t.replacers = {e: self.domain(p.domain_for(e)) for e in ENTIDADES}
        return _Unico(t) if unico else t

    def domain(self, nombre: str) -> Transform:
        """Transformación compartida de un dominio (una sola instancia por dominio)."""
        if nombre not in self._dominios:
            d = self.policy.domains.get(nombre)
            if d is not None:
                self._dominios[nombre] = self._crear(d.transform, d.params, nombre, d.unique)
            elif nombre in SCRUB_DEFAULTS:
                self._dominios[nombre] = self._crear(SCRUB_DEFAULTS[nombre], {}, nombre, False)
            else:
                raise PlanError(f"dominio «{nombre}» no definido")
        return self._dominios[nombre]

    def column(self, table: str, column: str, rule: ColumnRule) -> Transform:
        """Transformación de una columna (una sola instancia por columna)."""
        if rule.domain is not None:
            return self.domain(rule.domain)
        assert rule.transform is not None
        if (table, column) not in self._columnas:
            # Dominio implícito: misma columna → mismo resultado para el mismo valor
            self._columnas[(table, column)] = self._crear(
                rule.transform, rule.params, f"{table}.{column}", rule.unique
            )
        return self._columnas[(table, column)]

    def keep(self, table: str, column: str) -> Transform:
        return self._crear("keep", {}, f"{table}.{column}", False)

    def table_plan(self, table: str, columns: Sequence[str], row_key: str = "id") -> TablePlan:
        """Plan de una tabla con sus columnas REALES (en el orden del COPY)."""
        politica = self.policy.tables.get(table)
        if politica is None:
            raise PlanError(f"la tabla «{table}» no está en la política")
        avisos: list[str] = []
        if politica.mode == "keep_all":
            transforms = [self._crear("keep", {}, f"{table}.{c}", False) for c in columns]
        else:
            reglas = politica.rules()
            sobran = sorted(set(reglas) - set(columns))
            if sobran:
                raise PlanError(
                    f"{table}: la política tiene reglas para columnas que no existen: "
                    f"{', '.join(sobran)}"
                )
            faltan = [c for c in columns if c not in reglas]
            if faltan and self.policy.settings.unknown_columns == "fail":
                raise PlanError(
                    f"{table}: columnas sin regla (se deniega por defecto): {', '.join(faltan)}"
                )
            avisos += [
                f"{table}.{c}: sin regla, se conserva (unknown_columns: warn)" for c in faltan
            ]
            transforms = [
                self.column(table, c, reglas[c])
                if c in reglas
                else self._crear("keep", {}, f"{table}.{c}", False)
                for c in columns
            ]
        indice = list(columns).index(row_key) if row_key in columns else None
        return TablePlan(table, list(columns), transforms, indice, avisos)

    # ------------------------------------------------------------------ unicidad

    def unique_groups(self) -> list[tuple[Transform, list[tuple[str, str]]]]:
        """Transformaciones únicas y las columnas (tabla, columna) que las comparten.

        Un dominio único se resuelve sobre la UNIÓN de los valores de todas sus
        columnas: orders.customer_email debe dar el mismo falso que customers.email.
        """
        grupos: dict[int, tuple[Transform, list[tuple[str, str]]]] = {}
        for tabla, t in self.policy.tables.items():
            for columna, regla in t.rules().items():
                tr = self.column(tabla, columna, regla)
                if isinstance(tr, _Unico):
                    grupos.setdefault(id(tr), (tr, []))[1].append((tabla, columna))
        return list(grupos.values())

    def unique_targets(self) -> list[tuple[str, str]]:
        return [c for _, cols in self.unique_groups() for c in cols]

    def resolve_transform(self, t: Transform, originals: Iterable[str]) -> int:
        """Precalcula las colisiones de una transformación única. Devuelve cuántas."""
        if not isinstance(t, _Unico):
            raise PlanError(f"«{t.name}» no es única")
        interna = t.interna
        nuevos = resolve_unique(self.seeder, interna.domain, originals, interna.generate)
        t.intentos.update(nuevos)
        t._cache.clear()
        return len(nuevos)

    def resolve_unique(self, table: str, column: str, originals: Iterable[str]) -> int:
        """Igual que resolve_transform, por nombre de columna."""
        regla = self.policy.tables[table].rules()[column]
        return self.resolve_transform(self.column(table, column, regla), originals)
