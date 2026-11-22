{{- define "elmo.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "elmo.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "elmo.labels" -}}
{{ include "elmo.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "elmo.serviceAccountName" -}}
{{- .Values.serviceAccount.name | default (include "elmo.fullname" .) -}}
{{- end -}}

{{- define "elmo.secretKeySecret" -}}
{{- .Values.secretKey.existingSecret | default (printf "%s-secret-key" (include "elmo.fullname" .)) -}}
{{- end -}}

{{- define "elmo.claimName" -}}
{{- .Values.persistence.existingClaim | default (printf "%s-data" (include "elmo.fullname" .)) -}}
{{- end -}}
