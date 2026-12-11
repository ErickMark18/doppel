# Doppel

> *Doppelgänger de producción: idéntico en forma, falso en identidad.*

**Doppel** es una plataforma de **entornos de preview efímeros por Pull Request** que incluyen una **copia de la base de datos de producción anonimizada**, de forma determinista, conservando la integridad referencial y cumpliendo el RGPD. Cada PR obtiene en segundos su propia URL, su aplicación desplegada y sus datos realistas, y todo se destruye al cerrar el PR.

---

## Estado

| Fase | Estado |
|---|---|
| F0 · Preparación | ⏳ en curso (estado del arte, anteproyecto) |
| F1 · Laboratorio local + GitOps | ✅ cerrada |
| F2 · App de demo + «producción» simulada | ✅ cerrada |
| F3 · Previews por PR (sin datos de producción todavía) | ✅ cerrada |
| **F4 · Motor de anonimización `doppel-anon`** | ✅ cerrada |
| F5 – F9 | pendientes |

### Qué se ha probado de F4 (2026-12-11, prod-sim de 1,08 GB)

`doppel-anon run` como Job dentro del clúster, de `prod-sim` (252.000 clientes, 1,85 M pedidos, 3,8 M líneas, 75.908 tickets) a una base de datos vacía:

- ✅ **121 s en total** con un worker (8,0 M filas; fase de copia a ~136.000 filas/s). El destino ocupa 1.005 MB y la memoria del Job no pasa de ~560 MiB.
- ✅ **`verify` sin fugas** (24 comprobaciones): conteos iguales, las 6 FKs creadas y validadas, ningún email/DNI/teléfono/IBAN original en el destino, nombres y calles cambiados fila a fila, fechas y códigos postales generalizados, y nada de la PII de los tickets en su texto anonimizado.
- ✅ **El primer `verify` encontró fugas reales** y no dejó pasar la golden: unos pocos DNI y teléfonos falsos coincidían con el valor **real de otra persona** (~0,25 % por azar). Ahora una pasada previa evita esos valores: en esta base, 492 DNI y 334 teléfonos.
- **4 workers no son más rápidos que 1:** las transformaciones son Python y los hilos comparten el GIL. Con procesos se multiplicaría la memoria; queda como mejora futura (Python *free-threaded*).
- Pendiente (F5–F6): los **nombres de persona escritos en texto libre** no se detectan con expresiones regulares.

### Qué se ha probado de F3 (2026-12-10)

- ✅ **3 PRs abiertos a la vez → 3 URLs** (`http://pr-N.preview.127.0.0.1.nip.io`), cada una con el código de su rama.
- ✅ **163–171 s** desde que se abre el PR hasta que su URL responde 200, con CI incluido (`doppel_preview_ready_seconds`, publicado en el Pushgateway).
- ✅ Cada PR muestra en GitHub su despliegue (environment `preview-pr-N`) y un comentario con la URL.
- ✅ **Aislamiento:** desde un preview solo se llega a su propia base de datos; `prod-sim`, los demás previews e Internet están bloqueados (NetworkPolicies). Namespaces con Pod Security `restricted`, ResourceQuota y LimitRange.
- ✅ **Destrucción:** al cerrar los 3 PRs, en 2 min 12 s no queda ninguna Application, namespace, PVC ni PV (`make previews-clean-check`), y los despliegues de GitHub pasan a `inactive`.
- Memoria: el nodo pasa de ~3,6 GB a ~4,1 GB con tres previews abiertos.

### Cómo pedir un preview

Abre un PR contra `main` con la etiqueta **`preview`** (o añádesela después). En unos 3 minutos aparece un comentario con la URL. Al cerrarlo, fusionarlo o quitarle la etiqueta, el entorno se destruye solo. `make previews` lista los previews activos y sus tiempos.

### Qué se ha probado de F2 (2026-12-10)

- ✅ CI (GitHub Actions) en cada commit: tests de `mercado` y `datagen`, migraciones reales en PostgreSQL 18 con `alembic check`, y las imágenes `ghcr.io/erickmark18/doppel/{mercado,datagen}:<sha>` para amd64 y arm64.
- ✅ Argo CD despliega en `prod-sim` un PostgreSQL 18.7 con CloudNativePG, las migraciones (27 s) y `mercado` en http://mercado.127.0.0.1.nip.io.
- ✅ `datagen --scale 1` dentro del clúster: 215.000 clientes, 1,58 M de pedidos, 3,25 M de líneas y 65.000 tickets en **1 min 44 s** de carga (0,85 GB). Después se recalibró la escala para que `--scale 1` dé ~1 GB.
- ✅ Las trampas para la anonimización están presentes: `orders.customer_email` coincide siempre con `customers.email`, hay pedidos de 0 € y reembolsos negativos, un cliente con ~3.000 pedidos, apellidos de más de 100 caracteres, emojis, `+alias`, nulos y fechas en el cambio de hora.
- ⚠️ Grafana está apagado durante F2–F6 para ahorrar memoria (con 8 GB de RAM el Mac llegó a 10 GB de swap). Prometheus sigue activo.

### Qué se ha probado de F1 (2026-12-10, Docker con 6 GB)

- ✅ `make down && make up` reconstruye todo **sin pasos manuales** en **10 min 36 s** (2 min hasta Argo CD instalado + ~8,5 min hasta que las tres apps están `Synced/Healthy`).
- ✅ `make smoke`: tres apps `Synced/Healthy`, Argo CD y Grafana responden por `*.127.0.0.1.nip.io`, 15 targets de Prometheus activos y Sealed Secrets operativo.
- ✅ La clave de Sealed Secrets sobrevive a la reconstrucción: `make down` la guarda y el bootstrap la restaura (mismo certificado antes y después).
- ✅ `make validate` (kubeconform + `helm template`) y `make check-versions` pasan.
- ✅ Modo GitOps: la Application `root` lee `platform/argocd/apps/` desde este repositorio de GitHub y todas las apps quedan `Synced/Healthy`.
- Memoria en reposo: el contenedor del nodo ocupa ~3,9 GB de los 6 GB de Docker.

---

## Arranque rápido

**Requisitos:** Docker Desktop (o OrbStack) con **≥ 6 GB de RAM asignados** (`Settings → Resources`) y sin otros contenedores pesados en marcha. Con 4 GB el clúster arranca, pero el API server se queda sin memoria y Argo CD no consigue estabilizarse. Además, necesitas estas herramientas (si `brew` intenta compilar LLVM, descarga los binarios oficiales de GitHub):

```bash
brew install k3d kubectl helm kubeseal kubeconform jq yq argocd
```

```bash
make up        # crea el clúster k3d e instala Argo CD + la plataforma (≈ 5–10 min)
make wait      # espera a que todas las Applications estén Synced/Healthy
make smoke     # comprueba la Definición de Hecho de la Fase 1
make urls      # URLs y cómo obtener las contraseñas
make down      # destruye el clúster
make help      # todo lo demás
```

| Servicio | URL | Usuario | Contraseña |
|---|---|---|---|
| Argo CD | http://argocd.127.0.0.1.nip.io | `admin` | `make argocd-password` |
| mercado (prod-sim) | http://mercado.127.0.0.1.nip.io | — | — |
| Grafana (apagado en F2–F6) | http://grafana.127.0.0.1.nip.io | `admin` | `make grafana-password` |
| Prometheus | `make prometheus` → http://localhost:9090 | — | — |

> Si `*.nip.io` no resuelve, tu router o DNS bloquea las respuestas que apuntan a `127.0.0.1` (protección *DNS rebinding*). Usa otro DNS (p. ej. 1.1.1.1) o añade las entradas a `/etc/hosts`.

**Modo GitOps** (Argo CD sigue la rama `main` de este repositorio; si trabajas con un fork privado, registra antes un token de solo lectura con `scripts/connect-repo.sh`):

```bash
make bootstrap DOPPEL_REPO_URL=https://github.com/ErickMark18/doppel.git
```

---

## Visión en 30 segundos

```mermaid
flowchart LR
    Dev[Desarrollador abre PR<br/>con etiqueta 'preview'] --> CI[GitHub Actions<br/>build + lint PII]
    CI --> Reg[(Registry)]
    Argo[Argo CD ApplicationSet<br/>detecta el PR] --> NS[Namespace pr-42<br/>app desplegada]
    Golden[(Golden DB<br/>anonimizada cada noche)] -->|clon rápido| DB[(BD pr_42)]
    NS --> DB
    NS --> URL[https://pr-42.preview.dominio]
    URL -->|enlace en el PR| Dev
```

1. **Cada noche**, un job toma la BD de "producción", la **anonimiza** según una política versionada (`doppel.yaml`), verifica que no queda ningún dato original y publica una **golden DB**.
2. Al **abrir un PR** con la etiqueta `preview`, CI construye la imagen y comprueba que **ninguna columna nueva** carece de regla de anonimización.
3. **Argo CD** detecta el PR y despliega la app en un namespace aislado. Un job **clona la golden DB** en segundos.
4. La URL del preview aparece **en el propio PR**.
5. Al **cerrar o fusionar el PR**, todo se destruye.

---

## Estructura actual del repositorio

```
doppel/
├── Makefile                 # punto de entrada (make help)
├── versions.env             # versiones fijadas
├── .github/workflows/       # ci.yml (tests, imágenes, anuncio del preview) y pr-closed.yml
├── apps/mercado/            # app de demo: FastAPI + SQLAlchemy + Alembic + Jinja2
├── tools/datagen/           # generador de la «producción» (Faker es_ES + COPY)
├── tools/preview-probe/     # mide cuánto tarda un preview en responder
├── tools/doppel-anon/       # motor de anonimización determinista (política → transformaciones)
├── doppel.yaml              # política de anonimización de mercado
├── platform/
│   ├── bootstrap/           # k3d-config.yaml, argocd-values.yaml
│   ├── argocd/
│   │   ├── root.yaml        # Application raíz (app-of-apps)
│   │   └── apps/            # plataforma, prod-sim, doppel-system y los ApplicationSets de previews
│   ├── charts/mercado/      # chart de la app (Deployment, Service, Ingress, Job de migraciones)
│   ├── charts/preview/      # un preview: namespace aislado + mercado + sonda
│   ├── charts/preview-db/   # BD de un preview: clon de la golden + rol propio (hooks)
│   ├── charts/doppel-system/  # preview-pg (golden + BDs de PRs) y golden-refresh
│   ├── envs/prod-sim/       # Cluster de CloudNativePG + Job de datagen + rol de solo lectura
│   └── schemas/             # esquemas de kubeconform que el catálogo público no tiene al día
└── scripts/                 # bootstrap, smoke test y comprobación de limpieza de previews
```

### Desarrollo de la app y del generador

```bash
cd apps/mercado  && uv sync && uv run pytest     # tests con SQLite
cd tools/datagen && uv sync && uv run pytest
# Contra un PostgreSQL propio:
DATABASE_URL=postgresql://usuario:clave@localhost:5432/mercado uv run python -m mercado.migrate
DATABASE_URL=… uv run datagen --scale 0.05 --reset   # --scale 1 ≈ 1 GB; misma semilla → mismos datos
```

### Motor de anonimización (`doppel-anon`)

`doppel.yaml` dice qué hacer con **cada** columna de cada tabla; una columna sin regla detiene el proceso (denegar por defecto). Las transformaciones son deterministas: se siembran con HMAC-SHA256 y una clave secreta que nunca está en el repo, así que el mismo email da el mismo email falso en `customers`, en `orders` y dentro del texto de los tickets.

```bash
cd tools/doppel-anon && uv sync && uv run pytest
uv run doppel-anon validate --policy ../../doppel.yaml   # valida la política (código 2 si es inválida)
uv run doppel-anon explain  --policy ../../doppel.yaml   # tabla legible de las reglas
DOPPEL_HMAC_KEY=$(openssl rand -hex 32) \
  uv run doppel-anon sample --policy ../../doppel.yaml customers dni 12345678Z

# Copia anonimizada de una BD a otra VACÍA (necesita pg_dump y psql 18) y verificación de fugas
DOPPEL_HMAC_KEY=… uv run doppel-anon run --policy ../../doppel.yaml \
  --source postgresql://…/mercado --target postgresql://…/golden --report informe.json
uv run doppel-anon verify --policy ../../doppel.yaml --source … --target …   # código 3 si hay fugas
uv run pytest -m integration    # tests contra PostgreSQL 18 real (Docker + testcontainers)
```

`run` lee el origen en un único *snapshot* (`pg_export_snapshot`), crea las tablas con `pg_dump --section=pre-data`, copia cada tabla con `COPY` aplicando la política fila a fila y crea al final índices, claves y FKs (`--section=post-data`). Si la anonimización rompiera la integridad referencial, la creación de las FKs fallaría.

Los valores falsos siguen siendo válidos para la app: DNI/NIE con su letra, IBAN con sus dígitos de control, tarjetas que cumplen Luhn y emails siempre en `example.com/.org/.net` (RFC 2606). Es **seudonimización** en el sentido del RGPD: quien tenga la clave y el origen puede rehacer la correspondencia.

> Todos los datos son **ficticios**, generados con Faker. El proyecto nunca usa datos personales reales.
