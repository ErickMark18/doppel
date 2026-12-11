#!/bin/sh
# golden-refresh (tarea 5.1): anonimiza prod-sim en una BD nueva de preview-pg
# y, si verify sale limpio, la publica como «golden» con un swap atómico.
#
#   1. CREATE DATABASE golden_<fecha>        (vacía, dueña doppel_admin)
#   2. doppel-anon run (incluye verify)      ≠ 0 → DROP golden_<fecha> y fin
#   3. ALLOW_CONNECTIONS false, IS_TEMPLATE true
#   4. golden → golden_prev, golden_<fecha> → golden (una transacción)
#   5. Métricas al Pushgateway
#
# El paso «detect» de la especificación (§7.7) llegará con la tarea 6.3.
# Entradas (env): DOPPEL_ADMIN_DSN (BD de mantenimiento «doppel» de preview-pg),
# DOPPEL_SOURCE_DSN (prod-sim, rol de solo lectura), DOPPEL_HMAC_KEY,
# PUSHGATEWAY_URL (opcional) y DOPPEL_ANON_JOBS.
set -eu

inicio=$(date +%s)
nueva="golden_$(date -u +%Y%m%d_%H%M%S)"
base="${DOPPEL_ADMIN_DSN%/*}"
export DOPPEL_TARGET_DSN="$base/$nueva"

sql() { psql "$DOPPEL_ADMIN_DSN" -X -q -v ON_ERROR_STOP=1 -At "$@"; }

log() { echo "golden-refresh: $*" >&2; }

push() {
  # $1 = resultado (1 publicada, 0 fallida), $2 = código de salida, $3 = bytes
  [ -n "${PUSHGATEWAY_URL:-}" ] || return 0
  python3 - "$1" "$2" "$3" "$(( $(date +%s) - inicio ))" <<'EOF' || log "no se pudo publicar la métrica"
import sys, time, urllib.request
ok, code, size, secs = sys.argv[1:5]
body = f"""# TYPE doppel_golden_refresh_success gauge
doppel_golden_refresh_success {ok}
# TYPE doppel_golden_refresh_exit_code gauge
doppel_golden_refresh_exit_code {code}
# TYPE doppel_golden_refresh_duration_seconds gauge
doppel_golden_refresh_duration_seconds {secs}
# TYPE doppel_golden_size_bytes gauge
doppel_golden_size_bytes {size}
# TYPE doppel_golden_refresh_last_run_timestamp_seconds gauge
doppel_golden_refresh_last_run_timestamp_seconds {int(time.time())}
"""
if ok == "1":
    body += f"""# TYPE doppel_golden_refresh_last_success_timestamp_seconds gauge
doppel_golden_refresh_last_success_timestamp_seconds {int(time.time())}
"""
import os
url = os.environ["PUSHGATEWAY_URL"].rstrip("/") + "/metrics/job/golden-refresh"
req = urllib.request.Request(url, data=body.encode(), method="POST")
urllib.request.urlopen(req, timeout=10).read()
EOF
}

# Un Pod recién creado tarda unos segundos en entrar en las NetworkPolicies
# (kube-router en k3s): hasta entonces las conexiones a preview-pg se pierden.
for i in $(seq 1 30); do
  pg_isready -q -d "$DOPPEL_ADMIN_DSN" -t 2 && break
  [ "$i" -eq 30 ] && { log "preview-pg no responde"; exit 1; }
  sleep 2
done

# Restos de una ejecución anterior interrumpida (el Pod murió a medias)
restos=$(sql -c "SELECT datname FROM pg_database WHERE datname ~ '^golden_[0-9]{8}_[0-9]{6}$'")
for resto in $restos; do
  log "borrando restos de una ejecución anterior: $resto"
  sql -c "DROP DATABASE \"$resto\" WITH (FORCE)"
done

log "creando $nueva"
sql -c "CREATE DATABASE \"$nueva\""

set +e
doppel-anon run --policy /policy/doppel.yaml --jobs "${DOPPEL_ANON_JOBS:-1}"
codigo=$?
set -e

if [ "$codigo" -ne 0 ]; then
  case "$codigo" in
    2) log "la política no encaja con el esquema de prod-sim (código 2)" ;;
    3) log "verify ha encontrado fugas (código 3): la golden NO se publica" ;;
    *) log "doppel-anon ha fallado (código $codigo)" ;;
  esac
  sql -c "DROP DATABASE IF EXISTS \"$nueva\" WITH (FORCE)"
  push 0 "$codigo" 0
  exit "$codigo"
fi

# Los objetos pasan a pg_database_owner: en cada clon pr_N serán del dueño de la
# BD (el rol pr_N_app) sin tener que cambiar nada al clonar. Las secuencias
# ligadas a una columna cambian de dueño con su tabla.
psql "$DOPPEL_TARGET_DSN" -X -q -v ON_ERROR_STOP=1 <<'EOF'
DO $$ DECLARE r record; BEGIN
  FOR r IN SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
             AND c.relowner = current_user::regrole
             AND NOT (c.relkind = 'S' AND EXISTS (
               SELECT FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i')))
  LOOP
    EXECUTE format('ALTER %s public.%I OWNER TO pg_database_owner',
      CASE r.relkind WHEN 'S' THEN 'SEQUENCE' WHEN 'v' THEN 'VIEW'
                     WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'f' THEN 'FOREIGN TABLE'
                     ELSE 'TABLE' END, r.relname);
  END LOOP;
END $$;
EOF

# Plantilla sin conexiones: CREATE DATABASE … TEMPLATE falla si hay alguna abierta
sql -c "ALTER DATABASE \"$nueva\" WITH ALLOW_CONNECTIONS false IS_TEMPLATE true"

# La golden anterior pasa a golden_prev (para volver atrás a mano si hace falta)
if [ "$(sql -c "SELECT count(*) FROM pg_database WHERE datname = 'golden_prev'")" = 1 ]; then
  sql -c "ALTER DATABASE golden_prev IS_TEMPLATE false" -c "DROP DATABASE golden_prev WITH (FORCE)"
fi
sql <<EOF
BEGIN;
DO \$\$ BEGIN
  IF EXISTS (SELECT FROM pg_database WHERE datname = 'golden') THEN
    ALTER DATABASE golden RENAME TO golden_prev;
  END IF;
END \$\$;
ALTER DATABASE "$nueva" RENAME TO golden;
COMMIT;
EOF

tamano=$(sql -c "SELECT pg_database_size('golden')")
log "publicada $nueva como golden ($tamano bytes, $(( $(date +%s) - inicio )) s)"
push 1 0 "$tamano"
