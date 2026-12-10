#!/usr/bin/env bash
# Registra en Argo CD un repositorio PRIVADO de Doppel (p. ej. un fork).
# El repositorio oficial es público y no lo necesita.
#
# Usa un *fine-grained personal access token* de GitHub:
#   GitHub → Settings → Developer settings → Fine-grained tokens
#   - Repository access: solo ErickMark18/doppel
#   - Permissions: Contents: Read-only (+ Pull requests: Read-only para F3)
#
# Uso:
#   DOPPEL_REPO_URL=https://github.com/ErickMark18/doppel.git \
#   DOPPEL_REPO_TOKEN=github_pat_xxxxx \
#   ./scripts/connect-repo.sh
#
# El token solo viaja a un Secret del clúster; nunca se escribe en el repositorio.
set -euo pipefail

: "${DOPPEL_REPO_URL:?Define DOPPEL_REPO_URL}"
: "${DOPPEL_REPO_TOKEN:?Define DOPPEL_REPO_TOKEN}"
# Con tokens de GitHub por HTTPS el usuario es indiferente, pero no puede estar vacío
DOPPEL_REPO_USER="${DOPPEL_REPO_USER:-x-access-token}"
KCTX="${KUBE_CONTEXT:-k3d-doppel}"

kubectl --context "$KCTX" -n argocd create secret generic repo-doppel \
  --from-literal=type=git \
  --from-literal=url="$DOPPEL_REPO_URL" \
  --from-literal=username="$DOPPEL_REPO_USER" \
  --from-literal=password="$DOPPEL_REPO_TOKEN" \
  --dry-run=client -o yaml \
  | kubectl label --local -f - argocd.argoproj.io/secret-type=repository -o yaml \
  | kubectl --context "$KCTX" apply -f -

echo "✔ Repositorio registrado en Argo CD. Ahora: make bootstrap DOPPEL_REPO_URL=$DOPPEL_REPO_URL"
