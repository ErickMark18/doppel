# Doppel · laboratorio local
# `make help` lista los objetivos.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

include versions.env
export

CLUSTER            ?= doppel
AGENTS             ?= 0
SEALED_KEY_BACKUP  ?= $(HOME)/.doppel/sealed-secrets-key.yaml
TOOLS              := docker k3d kubectl helm kubeseal kubeconform jq yq
# Todas las órdenes apuntan explícitamente al clúster del laboratorio
KUBECTL            := kubectl --context k3d-$(CLUSTER)

##@ Clúster

.PHONY: up
up: cluster-up bootstrap ## Crea el clúster y despliega toda la plataforma

.PHONY: cluster-up
cluster-up: check-tools ## Crea el clúster k3d
	@if k3d cluster list $(CLUSTER) >/dev/null 2>&1; then \
	  echo "El clúster $(CLUSTER) ya existe"; \
	else \
	  k3d cluster create --config platform/bootstrap/k3d-config.yaml --agents $(AGENTS); \
	fi

.PHONY: bootstrap
bootstrap: ## Instala Argo CD y le entrega la plataforma (DOPPEL_REPO_URL=… para modo GitOps)
	./scripts/bootstrap.sh

.PHONY: down
down: ## Destruye el clúster (antes guarda la clave de Sealed Secrets si no hay copia)
	@if [[ ! -f "$(SEALED_KEY_BACKUP)" ]] && $(KUBECTL) get ns kube-system >/dev/null 2>&1; then \
	  $(MAKE) --no-print-directory sealed-secrets-backup || true; \
	fi
	k3d cluster delete $(CLUSTER)

.PHONY: rebuild
rebuild: down up ## Destruye y recrea todo (prueba de reproducibilidad de F1)

##@ Operación

.PHONY: status
status: ## Estado de las Applications de Argo CD
	@$(KUBECTL) -n argocd get applications -o custom-columns='APP:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,REVISION:.status.sync.revision'

.PHONY: wait
wait: ## Espera a que todas las Applications estén Synced/Healthy (máx. 15 min)
	@for i in $$(seq 1 90); do \
	  pending=$$($(KUBECTL) -n argocd get applications -o json | jq '[.items[] | select(.status.sync.status!="Synced" or .status.health.status!="Healthy")] | length'); \
	  [[ "$$pending" == "0" ]] && { echo "✔ Todas las Applications Synced/Healthy"; exit 0; }; \
	  echo "… $$pending pendiente(s)"; sleep 10; \
	done; echo "✖ Tiempo agotado"; $(MAKE) --no-print-directory status; exit 1

.PHONY: smoke
smoke: ## Comprueba las Definiciones de Hecho de las fases 1 y 2
	./scripts/smoke-test.sh

.PHONY: urls
urls: ## URLs y credenciales de la UI
	@echo "Argo CD  → http://argocd.127.0.0.1.nip.io    usuario: admin  contraseña: make argocd-password"
	@echo "Grafana  → http://grafana.127.0.0.1.nip.io   usuario: admin  contraseña: make grafana-password"
	@echo "Prometheus → make prometheus (port-forward a http://localhost:9090)"

.PHONY: argocd-password
argocd-password: ## Contraseña inicial del usuario admin de Argo CD
	@$(KUBECTL) -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo

.PHONY: grafana-password
grafana-password: ## Contraseña del usuario admin de Grafana
	@$(KUBECTL) -n observability get secret kube-prometheus-stack-grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo

.PHONY: prometheus
prometheus: ## Port-forward a la UI de Prometheus
	$(KUBECTL) -n observability port-forward svc/kube-prometheus-stack-prometheus 9090:9090

##@ Previews (F3)

.PHONY: previews
previews: ## Lista los previews: Applications pr-*, namespaces y tiempos de disponibilidad
	@echo "Applications:"; $(KUBECTL) -n argocd get applications -l doppel.dev/preview=true \
	  -o custom-columns='APP:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,SHA:.spec.source.targetRevision' 2>/dev/null || true
	@echo; echo "Namespaces:"; $(KUBECTL) get namespaces -l doppel.dev/preview=true 2>/dev/null || true
	@echo; echo "doppel_preview_ready_seconds (Pushgateway):"; \
	  $(KUBECTL) get --raw /api/v1/namespaces/observability/services/prometheus-pushgateway:9091/proxy/metrics 2>/dev/null \
	  | grep '^doppel_preview_ready_seconds' || echo "  (sin datos)"

.PHONY: previews-clean-check
previews-clean-check: ## Comprueba que no queda NADA de previews cerrados (tarea 3.6)
	./scripts/previews-clean-check.sh

##@ Secretos

.PHONY: sealed-secrets-backup
sealed-secrets-backup: ## Guarda la clave privada de Sealed Secrets FUERA del repo
	@mkdir -p "$$(dirname "$(SEALED_KEY_BACKUP)")" && chmod 700 "$$(dirname "$(SEALED_KEY_BACKUP)")"
	@$(KUBECTL) -n kube-system get secret -l sealedsecrets.bitnami.com/sealed-secrets-key -o yaml \
	  | yq 'del(.items[].metadata.resourceVersion, .items[].metadata.uid, .items[].metadata.creationTimestamp, .items[].metadata.managedFields)' \
	  > "$(SEALED_KEY_BACKUP)"
	@chmod 600 "$(SEALED_KEY_BACKUP)"
	@echo "✔ Clave guardada en $(SEALED_KEY_BACKUP) (no la subas a git)"

##@ Calidad

.PHONY: validate
validate: ## Valida los manifiestos (YAML + esquemas, incluidos CRDs de Argo CD)
	kubeconform -strict -summary \
	  -schema-location default \
	  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
	  platform/argocd/apps/
	@sed -e 's|$${DOPPEL_REPO_URL}|https://example.com/doppel.git|' -e 's|$${DOPPEL_REPO_REVISION}|main|' platform/argocd/root.yaml \
	  | kubeconform -strict -summary -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' -
	helm template argocd argo/argo-cd --version $(ARGOCD_CHART_VERSION) -n argocd -f platform/bootstrap/argocd-values.yaml >/dev/null && echo "✔ argocd-values.yaml renderiza"
	kubeconform -strict -summary \
	  -schema-location default \
	  -schema-location 'platform/schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
	  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
	  platform/envs/
	helm lint platform/charts/mercado --set image.tag=validate --set database.existingSecret=validate
	helm dependency update platform/charts/preview >/dev/null
	helm lint platform/charts/preview --set pr=1 --set headSha=validate --set host=pr-1.example \
	  --set mercado.image.tag=validate --set mercado.ingress.host=pr-1.example
	helm template pr-1 platform/charts/preview -n pr-1 --set pr=1 --set headSha=validate --set host=pr-1.example \
	  --set mercado.image.tag=validate --set mercado.ingress.host=pr-1.example | kubeconform -strict -summary -
	helm template mercado platform/charts/mercado --set image.tag=validate --set database.existingSecret=validate \
	  | kubeconform -strict -summary -
	helm lint platform/charts/preview-db --set pr=1
	helm template pr-1-db platform/charts/preview-db -n doppel-system --set pr=1 | kubeconform -strict -summary -
	helm lint platform/charts/doppel-system
	helm template doppel-system platform/charts/doppel-system -n doppel-system \
	  | kubeconform -strict -summary -schema-location default \
	    -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' -

.PHONY: check-versions
check-versions: ## Comprueba que versions.env y los manifiestos coinciden
	@grep -q "targetRevision: $(CERT_MANAGER_CHART_VERSION)$$" platform/argocd/apps/cert-manager.yaml || { echo "✖ cert-manager"; exit 1; }
	@grep -q "targetRevision: $(SEALED_SECRETS_CHART_VERSION)$$" platform/argocd/apps/sealed-secrets.yaml || { echo "✖ sealed-secrets"; exit 1; }
	@grep -q "targetRevision: $(KUBE_PROMETHEUS_STACK_CHART_VERSION)$$" platform/argocd/apps/kube-prometheus-stack.yaml || { echo "✖ kube-prometheus-stack"; exit 1; }
	@grep -q "targetRevision: $(CLOUDNATIVE_PG_CHART_VERSION)$$" platform/argocd/apps/cloudnative-pg.yaml || { echo "✖ cloudnative-pg"; exit 1; }
	@grep -q "targetRevision: $(PUSHGATEWAY_CHART_VERSION)$$" platform/argocd/apps/pushgateway.yaml || { echo "✖ prometheus-pushgateway"; exit 1; }
	@grep -q "image: $(CI_POSTGRES_IMAGE)$$" .github/workflows/ci.yml || { echo "✖ imagen de PostgreSQL de CI"; exit 1; }
	@tag=$$(yq ".goldenRefresh.tag" platform/charts/doppel-system/values.yaml); \
	  grep -q "image: ghcr.io/erickmark18/doppel/doppel-anon:$$tag$$" platform/charts/preview-db/values.yaml \
	  || { echo "✖ golden-refresh y preview-db deben usar la misma imagen de doppel-anon"; exit 1; }
	@grep -q "imageName: $(POSTGRES_IMAGE)$$" platform/envs/prod-sim/cluster.yaml || { echo "✖ imagen de PostgreSQL de prod-sim"; exit 1; }
	@grep -q "image: $(POSTGRES_IMAGE)$$" platform/charts/doppel-system/values.yaml || { echo "✖ imagen de PostgreSQL de preview-pg"; exit 1; }
	@for f in apps/mercado/Dockerfile tools/datagen/Dockerfile tools/preview-probe/Dockerfile tools/doppel-anon/Dockerfile; do \
	  grep -q "FROM $(PYTHON_IMAGE) " $$f && grep -q "FROM $(UV_IMAGE) " $$f || { echo "✖ imágenes base de $$f"; exit 1; }; done
	@echo "✔ Versiones coherentes"

.PHONY: check-tools
check-tools: ## Verifica que las herramientas necesarias están instaladas
	@missing=0; for t in $(TOOLS); do command -v $$t >/dev/null || { echo "✖ falta $$t (brew install $$t)"; missing=1; }; done; \
	docker info >/dev/null 2>&1 || { echo "✖ Docker no está arrancado"; missing=1; }; \
	exit $$missing

##@ Ayuda

.PHONY: help
help:
	@awk 'BEGIN {FS = ":.*##"} /^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} /^[a-zA-Z_-]+:.*##/ {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
