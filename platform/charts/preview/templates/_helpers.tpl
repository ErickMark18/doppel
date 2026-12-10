{{- define "preview.pr" -}}
{{- required "pr es obligatorio" .Values.pr | toString -}}
{{- end -}}

{{- define "preview.sha" -}}
{{- $sha := required "headSha es obligatorio" .Values.headSha -}}
{{- if eq $sha "latest" -}}{{- fail "headSha no puede ser latest" -}}{{- end -}}
{{- $sha -}}
{{- end -}}

{{- define "preview.labels" -}}
doppel.dev/preview: "true"
doppel.dev/pr: {{ include "preview.pr" . | quote }}
app.kubernetes.io/part-of: doppel-preview
{{- end -}}

{{- define "preview.securityContext" -}}
runAsNonRoot: true
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}
