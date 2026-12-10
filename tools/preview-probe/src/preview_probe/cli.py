"""Sonda de disponibilidad de un preview (tarea 3.7, especificación §9).

Se ejecuta como hook PostSync de Argo CD en el namespace del preview:

1. Espera a que la URL pública del preview responda 200. La pide al Ingress
   (Traefik) con la cabecera Host del preview, así que mide la ruta completa.
2. Calcula el tiempo desde el instante de referencia, que es el más reciente de:
   - la apertura del PR (primer despliegue), o
   - la fecha del commit desplegado (despliegues posteriores del mismo PR).
3. Publica doppel_preview_ready_seconds en el Pushgateway.

Solo usa la biblioteca estándar. Nunca hace fallar la sincronización: si algo
va mal, lo registra y termina con código 0.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

API = "https://api.github.com"


def log(evento: str, **campos: object) -> None:
    print(json.dumps({"evento": evento, **campos}, ensure_ascii=False), flush=True)


def _fecha(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _github(ruta: str, timeout: float = 10) -> dict:
    peticion = urllib.request.Request(
        API + ruta,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "doppel-preview-probe"},
    )
    with urllib.request.urlopen(peticion, timeout=timeout) as r:
        return json.load(r)


def instante_referencia(repo: str, pr: str, sha: str) -> datetime:
    """El más reciente entre la apertura del PR y la fecha del commit desplegado."""
    abierto = _fecha(_github(f"/repos/{repo}/pulls/{pr}")["created_at"])
    commit = _fecha(_github(f"/repos/{repo}/commits/{sha}")["commit"]["committer"]["date"])
    return max(abierto, commit)


def esperar_200(url: str, host: str, timeout: float, intervalo: float = 2) -> float:
    """Espera a que url (con cabecera Host) responda 200. Devuelve el instante (epoch)."""
    limite = time.monotonic() + timeout
    while True:
        try:
            peticion = urllib.request.Request(url, headers={"Host": host})
            with urllib.request.urlopen(peticion, timeout=5) as r:
                if r.status == 200:
                    return time.time()
        except urllib.error.URLError, TimeoutError, ConnectionError:
            pass
        if time.monotonic() > limite:
            raise TimeoutError(f"{host} no responde 200 tras {timeout:.0f} s")
        time.sleep(intervalo)


def cuerpo_metricas(segundos: float, sha: str, tecnica: str, listo_epoch: float) -> str:
    etiquetas = f'technique="{tecnica}",sha="{sha[:12]}"'
    return (
        "# TYPE doppel_preview_ready_seconds gauge\n"
        "# HELP doppel_preview_ready_seconds Segundos desde la apertura del PR (o el "
        "commit) hasta que la URL del preview responde 200\n"
        f"doppel_preview_ready_seconds{{{etiquetas}}} {segundos:.1f}\n"
        "# TYPE doppel_preview_ready_timestamp_seconds gauge\n"
        f"doppel_preview_ready_timestamp_seconds{{{etiquetas}}} {listo_epoch:.0f}\n"
    )


def publicar(pushgateway: str, pr: str, cuerpo: str) -> None:
    """PUT al grupo job=doppel_preview, pr=N: sustituye el valor anterior de ese PR."""
    url = f"{pushgateway.rstrip('/')}/metrics/job/doppel_preview/pr/{pr}"
    peticion = urllib.request.Request(url, data=cuerpo.encode(), method="PUT")
    with urllib.request.urlopen(peticion, timeout=10):
        pass


def main() -> int:
    env = os.environ
    pr, sha, repo = env["PR_NUMBER"], env["HEAD_SHA"], env["GITHUB_REPOSITORY"]
    host = env["PREVIEW_HOST"]
    url = env.get("PREVIEW_URL", "http://traefik.kube-system.svc/readyz")
    tecnica = env.get("TECHNIQUE", "empty")
    pushgateway = env.get("PUSHGATEWAY_URL", "")
    try:
        listo = esperar_200(url, host, float(env.get("PROBE_TIMEOUT_SECONDS", "900")))
        referencia = instante_referencia(repo, pr, sha)
    except Exception as exc:  # la sonda nunca debe romper la sincronización
        log("error", pr=pr, sha=sha, detalle=str(exc))
        return 0
    segundos = max(0.0, listo - referencia.timestamp())
    log(
        "preview_listo",
        pr=pr,
        sha=sha,
        host=host,
        technique=tecnica,
        referencia=referencia.isoformat(),
        segundos=round(segundos, 1),
    )
    if pushgateway:
        try:
            publicar(pushgateway, pr, cuerpo_metricas(segundos, sha, tecnica, listo))
            log("metrica_publicada", pushgateway=pushgateway)
        except Exception as exc:
            log("error", detalle=f"Pushgateway: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
