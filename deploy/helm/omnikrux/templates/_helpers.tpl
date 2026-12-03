{{- define "omnikrux.name" -}}{{ .Release.Name }}-omnikrux{{- end -}}
{{- define "omnikrux.labels" -}}
app.kubernetes.io/name: omnikrux
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "omnikrux.secretName" -}}{{ .Values.existingJoinKeySecret | default (printf "%s-join-key" (include "omnikrux.name" .)) }}{{- end -}}
{{/* Pod environment every container shares. */}}
{{- define "omnikrux.joinKeyEnv" -}}
- name: OMNIKRUX_JOIN_KEY
  valueFrom:
    secretKeyRef: {name: {{ include "omnikrux.secretName" . }}, key: join-key}
{{- end -}}
{{- define "omnikrux.podSecurity" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  fsGroupChangePolicy: OnRootMismatch
  seccompProfile: {type: RuntimeDefault}
{{- end -}}
{{- define "omnikrux.containerSecurity" -}}
securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
{{- end -}}
