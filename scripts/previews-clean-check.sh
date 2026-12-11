#!/usr/bin/env bash
# Tarea 3.6: comprueba que no queda nada de los previews de PRs cerrados.
#   - Ninguna Application pr-* cuyo PR ya no tenga preview
#   - Ningún namespace pr-* huérfano (sin su Application)
#   - Ningún PVC ni PV de un namespace pr-*
#   - (F5) Ninguna Application pr-*-db ni BD pr_* / rol pr_*_app en preview-pg
# Uso: scripts/previews-clean-check.sh [número de PR…]
#   Sin argumentos exige que no quede NINGÚN preview; con números, que no
#   quede nada de esos PRs concretos.
set -uo pipefail

KCTX="${KUBE_CONTEXT:-k3d-doppel}"
k() { kubectl --context "$KCTX" "$@"; }

fail=0
ok()  { printf '  \033[32m✔\033[0m %s\n' "$*"; }
bad() { printf '  \033[31m✖\033[0m %s\n' "$*"; fail=1; }

if [[ $# -gt 0 ]]; then
  nums="($(IFS='|'; echo "$*"))"
else
  nums='[0-9]+'
fi
patron="^pr-${nums}$"

apps=$(k -n argocd get applications -o name 2>/dev/null | sed 's|.*/||' | grep -E "$patron")
nss=$(k get namespaces -o name 2>/dev/null | sed 's|.*/||' | grep -E "$patron")
pvcs=$(k get pvc -A --no-headers 2>/dev/null | awk '{print $1}' | grep -E "$patron")
dbapps=$(k -n argocd get applications -o name 2>/dev/null | sed 's|.*/||' | grep -E "^pr-${nums}-db$")
# Como superusuario local dentro del Pod (solo lectura de catálogos)
pg() { k -n doppel-system exec preview-pg-1 -c postgres -- psql -U postgres -XAt -c "$1" 2>/dev/null; }
dbs=$(pg "SELECT datname FROM pg_database WHERE datname ~ '^pr_${nums}$'")
roles=$(pg "SELECT rolname FROM pg_roles WHERE rolname ~ '^pr_${nums}_app$'")
pvs=$(k get pv -o jsonpath='{range .items[*]}{.spec.claimRef.namespace}{"\n"}{end}' 2>/dev/null | grep -E "$patron")

echo "Restos de previews (${*:-todos}):"
[[ -z "$apps" ]] && ok "sin Applications" || bad "Applications: $(echo $apps)"
[[ -z "$nss" ]]  && ok "sin namespaces"   || bad "namespaces: $(echo $nss)"
[[ -z "$pvcs" ]] && ok "sin PVCs"         || bad "PVCs en: $(echo $pvcs | tr ' ' '\n' | sort -u | xargs)"
[[ -z "$pvs" ]]  && ok "sin PVs"          || bad "PVs de: $(echo $pvs | tr ' ' '\n' | sort -u | xargs)"
[[ -z "$dbapps" ]] && ok "sin Applications pr-N-db" || bad "Applications de BD: $(echo $dbapps)"
[[ "$(pg 'SELECT 1')" == 1 ]] || bad "no se puede consultar preview-pg (¿está arrancado?)"
[[ -z "$dbs" ]]    && ok "sin BDs pr_N en preview-pg" || bad "BDs: $(echo $dbs)"
[[ -z "$roles" ]]  && ok "sin roles pr_N_app"         || bad "roles: $(echo $roles)"
exit $fail
