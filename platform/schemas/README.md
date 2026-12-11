# Esquemas de kubeconform que el catálogo de datreeio aún no tiene al día.
Se extraen del CRD instalado por la versión fijada del operador:

```bash
kubectl --context k3d-doppel get crd databases.postgresql.cnpg.io -o json \
  | jq '.spec.versions[] | select(.name=="v1") | .schema.openAPIV3Schema' > database_v1.json
```

- `database_v1.json`: `Database` (postgresql.cnpg.io) de CloudNativePG 1.31 (campo `permissions`).
