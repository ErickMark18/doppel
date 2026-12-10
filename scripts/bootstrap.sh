#!/usr/bin/env bash
# Instala Argo CD en el clúster actual y le entrega el control de la plataforma.
#
# Dos modos:
#   - GitOps (recomendado): si DOPPEL_REPO_URL está definida, se crea la
#     Application raíz y Argo CD lee platform/argocd/apps/ desde git.
#   - Local (sin repo remoto todavía): se aplican los manifiestos de
#     platform/argocd/apps/ directamente. Argo CD los instala igual, pero los
#     cambios en git no se propagan solos: hay que repetir `make bootstrap`.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=/dev/null
set -a; source "$ROOT/versions.env"; set +a

DOPPEL_REPO_REVISION="${DOPPEL_REPO_REVISION:-main}"
SEALED_KEY_BACKUP="${SEALED_KEY_BACKUP:-$HOME/.doppel/sealed-secrets-key.yaml}"

log() { printf '\033[1;34m▸ %s\033[0m\n' "$*"; }

log "Contexto de kubectl: $(kubectl config current-context)"
if [[ "$(kubectl config current-context)" != "k3d-doppel" && "${DOPPEL_ALLOW_OTHER_CONTEXT:-}" != "1" ]]; then
  echo "✖ El contexto actual no es k3d-doppel. Exporta DOPPEL_ALLOW_OTHER_CONTEXT=1 si es intencionado." >&2
  exit 1
fi

# 1) Restaurar la clave de Sealed Secrets ANTES de instalar el controlador,
#    para que los SealedSecret cifrados con ella sigan siendo descifrables.
if [[ -f "$SEALED_KEY_BACKUP" ]]; then
  log "Restaurando clave de Sealed Secrets desde $SEALED_KEY_BACKUP"
  kubectl apply -f "$SEALED_KEY_BACKUP" >/dev/null
else
  log "Sin copia de la clave de Sealed Secrets (se generará una nueva; haz 'make sealed-secrets-backup')"
fi

# 2) Argo CD
log "Instalando Argo CD (chart $ARGOCD_CHART_VERSION)"
helm repo add argo https://argoproj.github.io/argo-helm >/dev/null 2>&1 || true
helm repo update argo >/dev/null
helm upgrade --install argocd argo/argo-cd \
  --namespace argocd --create-namespace \
  --version "$ARGOCD_CHART_VERSION" \
  --values "$ROOT/platform/bootstrap/argocd-values.yaml" \
  --wait --timeout 10m

# 3) Entregar el control a Argo CD
if [[ -n "${DOPPEL_REPO_URL:-}" ]]; then
  log "Modo GitOps: Application raíz → $DOPPEL_REPO_URL ($DOPPEL_REPO_REVISION)"
  sed -e "s|\${DOPPEL_REPO_URL}|$DOPPEL_REPO_URL|" \
      -e "s|\${DOPPEL_REPO_REVISION}|$DOPPEL_REPO_REVISION|" \
      "$ROOT/platform/argocd/root.yaml" | kubectl apply -f -
else
  log "Modo local: aplicando platform/argocd/apps/ directamente (define DOPPEL_REPO_URL para modo GitOps)"
  kubectl apply -f "$ROOT/platform/argocd/apps/"
fi

log "Bootstrap terminado. Sigue el progreso con: make status"
