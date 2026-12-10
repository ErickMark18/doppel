#!/usr/bin/env bash
# Comprueba que el laboratorio está sano (Definiciones de Hecho de F1 y F2).
# Sale con código 0 solo si todo está bien.
set -uo pipefail

KCTX="${KUBE_CONTEXT:-k3d-doppel}"
k() { kubectl --context "$KCTX" "$@"; }

fail=0
ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31m✖\033[0m %s\n' "$*"; fail=1; }

echo "Applications de Argo CD:"
expected=(cert-manager sealed-secrets kube-prometheus-stack prometheus-pushgateway cloudnative-pg prod-sim mercado-prod-sim)
for app in "${expected[@]}"; do
  sync=$(k -n argocd get application "$app" -o jsonpath='{.status.sync.status}' 2>/dev/null)
  health=$(k -n argocd get application "$app" -o jsonpath='{.status.health.status}' 2>/dev/null)
  if [[ "$sync" == "Synced" && "$health" == "Healthy" ]]; then
    ok "$app ($sync/$health)"
  else
    bad "$app (sync=${sync:-?} health=${health:-?})"
  fi
done

echo "Endpoints HTTP:"
check_http() {
  local name=$1 url=$2
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url")
  if [[ "$code" =~ ^(200|301|302)$ ]]; then ok "$name → $url ($code)"; else bad "$name → $url (HTTP $code)"; fi
}
check_http "Argo CD" "http://argocd.127.0.0.1.nip.io/healthz"
check_http "mercado (prod-sim)" "http://mercado.127.0.0.1.nip.io/readyz"
# Grafana puede estar apagado para ahorrar memoria (ver kube-prometheus-stack.yaml)
if k -n observability get deployment kube-prometheus-stack-grafana >/dev/null 2>&1; then
  check_http "Grafana" "http://grafana.127.0.0.1.nip.io/api/health"
else
  ok "Grafana apagado a propósito (grafana.enabled=false)"
fi

echo "Prometheus:"
# Consulta a través del proxy del API server (la imagen de Prometheus no trae wget/curl)
PROM="/api/v1/namespaces/observability/services/kube-prometheus-stack-prometheus:http-web/proxy/api/v1/query"
total=$(k get --raw "$PROM?query=count(up)" 2>/dev/null | jq -r '.data.result[0].value[1] // empty')
down=$(k get --raw "$PROM?query=up%3D%3D0" 2>/dev/null | jq -r '.data.result[] | "\(.metric.job) (\(.metric.instance))"')
if [[ -z "$total" ]]; then
  bad "no se puede consultar Prometheus"
elif [[ -n "$down" ]]; then
  bad "targets caídos: $(echo "$down" | paste -sd ',' -)"
else
  ok "$total targets, todos responden (up==1)"
fi

echo "Sealed Secrets:"
if command -v kubeseal >/dev/null && kubeseal --context "$KCTX" --fetch-cert >/dev/null 2>&1; then ok "kubeseal obtiene el certificado del controlador"; else bad "kubeseal no puede obtener el certificado"; fi

echo "prod-sim:"
clientes=$(k -n prod-sim exec prod-sim-db-1 -c postgres -- psql -U postgres -d mercado -Atc "SELECT count(*) FROM customers" 2>/dev/null)
if [[ "${clientes:-0}" -gt 0 ]]; then ok "la base de datos tiene $clientes clientes"; else bad "la base de datos de prod-sim está vacía o no responde"; fi

echo
if [[ $fail -eq 0 ]]; then echo "✔ Fases 1 y 2 OK"; else echo "✖ Hay problemas (ver arriba)"; fi
exit $fail
