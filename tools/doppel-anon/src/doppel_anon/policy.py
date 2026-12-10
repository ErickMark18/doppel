"""Formato y validación de doppel.yaml (tarea 4.1, especificación §7.2).

Los modelos de Pydantic validan la política y generan su JSON Schema
(`doppel-anon schema`), que sirve también para el autocompletado del editor.
La validación es estricta: un campo desconocido (una errata) es un error.
"""

import re
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from doppel_anon.transforms import REGISTRY, SCRUB_DEFAULTS

#: Nombres de columna que parecen PII: si se conservan con keep, se exige una
#: justificación en `exceptions` (la aplica también el lint de F6)
PII_LIKE = re.compile(
    r"email|e_?mail|mail|phone|tel[eé]fono|movil|m[oó]vil|dni|nie|nif|iban|card|tarjeta|"
    r"name|nombre|apellido|surname|street|calle|direcci[oó]n|address|birth|nacimiento|"
    r"postal|zip|ip_?addr|passport|pasaporte|ssn",
    re.IGNORECASE,
)

TransformName = Annotated[str, Field(json_schema_extra={"enum": sorted(REGISTRY)})]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ColumnRule(_Strict):
    """Regla de una columna: una transformación o un dominio compartido."""

    transform: TransformName | None = None
    domain: str | None = Field(default=None, description="Dominio definido en `domains`")
    params: dict[str, Any] = Field(default_factory=dict)
    unique: bool = Field(default=False, description="La columna tiene restricción UNIQUE")

    @model_validator(mode="after")
    def _uno_de_los_dos(self) -> Self:
        if (self.transform is None) == (self.domain is None):
            raise ValueError("indica `transform` o `domain` (uno de los dos)")
        if self.domain is not None and self.params:
            raise ValueError("con `domain`, los parámetros van en la definición del dominio")
        return self


class Domain(_Strict):
    """Columnas que representan «la misma cosa» y deben transformarse igual."""

    transform: TransformName
    params: dict[str, Any] = Field(default_factory=dict)
    unique: bool = False


class Table(_Strict):
    mode: Literal["rules", "keep_all"] = "rules"
    columns: dict[str, TransformName | ColumnRule] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        if self.mode == "keep_all" and self.columns:
            raise ValueError("una tabla keep_all no lleva `columns`")
        if self.mode == "rules" and not self.columns:
            raise ValueError("faltan las reglas de `columns` (o usa mode: keep_all)")
        return self

    def rules(self) -> dict[str, ColumnRule]:
        return {
            c: r if isinstance(r, ColumnRule) else ColumnRule(transform=r)
            for c, r in self.columns.items()
        }


class Settings(_Strict):
    #: fail: una columna sin regla aborta (denegar por defecto); warn: se conserva y se avisa
    unknown_columns: Literal["fail", "warn"] = "fail"
    hmac_key_env: str = Field(default="DOPPEL_HMAC_KEY", pattern=r"^[A-Z_][A-Z0-9_]*$")
    locale: Literal["es_ES"] = "es_ES"


class PolicyException(_Strict):
    column: str = Field(pattern=r"^[A-Za-z_][\w$]*\.[A-Za-z_][\w$]*$")
    reason: str = Field(min_length=10)


class Policy(_Strict):
    version: Literal[1]
    settings: Settings = Field(default_factory=Settings)
    domains: dict[str, Domain] = Field(default_factory=dict)
    tables: dict[str, Table]
    exceptions: list[PolicyException] = Field(default_factory=list)

    @model_validator(mode="after")
    def _semantica(self) -> Self:
        errores: list[str] = []

        def comprobar(donde: str, nombre: str, params: dict[str, Any], unique: bool) -> None:
            tipo = REGISTRY.get(nombre)
            if tipo is None:
                errores.append(f"{donde}: transformación desconocida «{nombre}»")
                return
            try:
                tipo.Params.model_validate(params)
            except ValidationError as exc:
                for e in exc.errors():
                    campo = ".".join(str(x) for x in e["loc"]) or "params"
                    errores.append(f"{donde}.params.{campo}: {e['msg']}")
            if unique and not tipo.supports_unique:
                errores.append(f"{donde}: «{nombre}» no admite unique: true")

        for nombre, dominio in self.domains.items():
            comprobar(f"domains.{nombre}", dominio.transform, dominio.params, dominio.unique)
            tipo = REGISTRY.get(dominio.transform)
            if tipo is not None and tipo.uses_row_key:
                errores.append(
                    f"domains.{nombre}: «{dominio.transform}» depende de la fila "
                    "y no puede ser un dominio compartido"
                )

        for tabla, t in self.tables.items():
            for columna, regla in t.rules().items():
                donde = f"tables.{tabla}.columns.{columna}"
                if regla.domain is not None:
                    dominio_ = self.domains.get(regla.domain)
                    if dominio_ is None:
                        errores.append(f"{donde}: dominio «{regla.domain}» no definido")
                    elif regla.unique and not dominio_.unique:
                        errores.append(f"{donde}: unique va en el dominio «{regla.domain}»")
                elif regla.transform is not None:
                    comprobar(donde, regla.transform, regla.params, regla.unique)
                    if regla.transform == "scrub.text":
                        self._comprobar_scrub(donde, regla.params, errores)

        conservadas = {
            f"{tabla}.{c}"
            for tabla, t in self.tables.items()
            for c, r in t.rules().items()
            if r.transform == "keep"
        } | {f"{tabla}.*" for tabla, t in self.tables.items() if t.mode == "keep_all"}
        for i, exc in enumerate(self.exceptions):
            tabla = exc.column.split(".")[0]
            if exc.column not in conservadas and f"{tabla}.*" not in conservadas:
                errores.append(f"exceptions[{i}]: {exc.column} no tiene la regla keep")

        if errores:
            raise ValueError("\n".join(errores))
        return self

    def _comprobar_scrub(self, donde: str, params: dict[str, Any], errores: list[str]) -> None:
        for entidad, dominio in (params.get("domains") or {}).items():
            if dominio not in self.domains and dominio not in SCRUB_DEFAULTS:
                errores.append(
                    f"{donde}: scrub.text usa el dominio «{dominio}» para "
                    f"«{entidad}», pero no está definido"
                )

    def kept_pii_like(self) -> list[str]:
        """Columnas conservadas cuyo nombre parece PII y no tienen justificación."""
        justificadas = {e.column for e in self.exceptions}
        return sorted(
            f"{tabla}.{c}"
            for tabla, t in self.tables.items()
            for c, r in t.rules().items()
            if r.transform == "keep" and PII_LIKE.search(c) and f"{tabla}.{c}" not in justificadas
        )


class PolicyError(Exception):
    """Política inválida (código de salida 2)."""

    def __init__(self, errores: list[str]) -> None:
        super().__init__("\n".join(errores))
        self.errores = errores


def load_policy(path: str | Path) -> Policy:
    try:
        datos = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyError([f"no se puede leer {path}: {exc}"]) from exc
    try:
        return Policy.model_validate(datos)
    except ValidationError as exc:
        errores: list[str] = []
        for e in exc.errors():
            donde = ".".join(
                str(x) for x in e["loc"] if not str(x).startswith(("str", "ColumnRule"))
            )
            mensaje = e["msg"].removeprefix("Value error, ")
            errores.extend(f"{donde}: {m}" if donde else m for m in mensaje.splitlines())
        raise PolicyError(errores) from exc


def json_schema() -> dict[str, Any]:
    esquema = Policy.model_json_schema()
    esquema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    esquema["title"] = "Política de anonimización de Doppel (doppel.yaml)"
    return esquema
