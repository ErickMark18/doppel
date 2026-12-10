{{- define "mercado.fullname" -}}
{{- default .Release.Name .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "mercado.labels" -}}
app.kubernetes.io/name: mercado
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | trunc 12 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "mercado.selectorLabels" -}}
app.kubernetes.io/name: mercado
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "mercado.image" -}}
{{- $tag := required "image.tag es obligatorio (SHA del commit; nunca latest)" .Values.image.tag -}}
{{- if eq $tag "latest" -}}{{- fail "image.tag no puede ser latest" -}}{{- end -}}
{{ .Values.image.repository }}:{{ $tag }}
{{- end -}}

{{- define "mercado.env" -}}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ required "database.existingSecret es obligatorio" .Values.database.existingSecret }}
      key: {{ .Values.database.urlKey }}
- name: MERCADO_ENTORNO
  value: {{ .Values.entorno | quote }}
{{- end -}}

{{- define "mercado.securityContext" -}}
runAsNonRoot: true
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}
