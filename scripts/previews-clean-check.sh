#!/usr/bin/env bash
# Tarea 3.6: comprueba que no queda nada de los previews de PRs cerrados.
#   - Ninguna Application pr-* cuyo PR ya no tenga preview
#   - Ningún namespace pr-* huérfano (sin su Application)
#   - Ningún PVC ni PV de un namespace pr-*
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
  patron="^pr-($(IFS='|'; echo "$*"))$"
else
  patron='^pr-[0-9]+$'
fi

apps=$(k -n argocd get applications -o name 2>/dev/null | sed 's|.*/||' | grep -E "$patron")
nss=$(k get namespaces -o name 2>/dev/null | sed 's|.*/||' | grep -E "$patron")
pvcs=$(k get pvc -A --no-headers 2>/dev/null | awk '{print $1}' | grep -E "$patron")
pvs=$(k get pv -o jsonpath='{range .items[*]}{.spec.claimRef.namespace}{"\n"}{end}' 2>/dev/null | grep -E "$patron")

echo "Restos de previews (${*:-todos}):"
[[ -z "$apps" ]] && ok "sin Applications" || bad "Applications: $(echo $apps)"
[[ -z "$nss" ]]  && ok "sin namespaces"   || bad "namespaces: $(echo $nss)"
[[ -z "$pvcs" ]] && ok "sin PVCs"         || bad "PVCs en: $(echo $pvcs | tr ' ' '\n' | sort -u | xargs)"
[[ -z "$pvs" ]]  && ok "sin PVs"          || bad "PVs de: $(echo $pvs | tr ' ' '\n' | sort -u | xargs)"
exit $fail
