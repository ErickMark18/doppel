# Doppel

> *Doppelgänger de producción: idéntico en forma, falso en identidad.*

**Doppel** es una plataforma de **entornos de preview efímeros por Pull Request** que incluyen una **copia de la base de datos de producción anonimizada**, de forma determinista, conservando la integridad referencial y cumpliendo el RGPD. Cada PR obtiene en segundos su propia URL, su aplicación desplegada y sus datos realistas, y todo se destruye al cerrar el PR.

Es la implementación de la **Propuesta C** de `../propuestas-tfg-cloud-devops.md` (fuera del repositorio).

---

## Estado

| Fase | Estado |
|---|---|
| F0 · Preparación | ⏳ en curso (estado del arte, anteproyecto) |
| **F1 · Laboratorio local + GitOps** | ✅ implementada y verificada en modo local · ⏳ falta conectar Argo CD al repo de GitHub (tarea 1.6) |
| F2 – F9 | pendientes |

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
| Grafana | http://grafana.127.0.0.1.nip.io | `admin` | `make grafana-password` |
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
├── platform/
│   ├── bootstrap/           # k3d-config.yaml, argocd-values.yaml
│   └── argocd/
│       ├── root.yaml        # Application raíz (app-of-apps)
│       └── apps/            # cert-manager, sealed-secrets, kube-prometheus-stack
└── scripts/                 # bootstrap.sh, connect-repo.sh, smoke-test.sh
```
