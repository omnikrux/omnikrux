{{- define "omnikrux.name" -}}{{ .Release.Name }}-omnikrux{{- end -}}
{{- define "omnikrux.labels" -}}
app.kubernetes.io/name: omnikrux
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "omnikrux.secretName" -}}{{ .Values.existingJoinKeySecret | default (printf "%s-join-key" (include "omnikrux.name" .)) }}{{- end -}}
{{/* The apps that join the hub, each with its own join key. */}}
{{- define "omnikrux.appIds" -}}kubernetes monitoring email calendar{{- end -}}
{{/* The hub's environment: every app's join key (the key tells the hub which app calls). */}}
{{- define "omnikrux.hubJoinKeys" -}}
{{- range $id := splitList " " (include "omnikrux.appIds" .) }}
- name: OMNIKRUX_JOIN_KEY_{{ upper $id }}
  valueFrom:
    secretKeyRef: {name: {{ include "omnikrux.secretName" $ }}, key: join-key-{{ $id }}}
{{- end }}
{{- end -}}
{{/* An app's environment: its own join key only. Call with (dict "root" $ "id" $id). */}}
{{- define "omnikrux.appJoinKey" -}}
- name: OMNIKRUX_JOIN_KEY
  valueFrom:
    secretKeyRef: {name: {{ include "omnikrux.secretName" .root }}, key: join-key-{{ .id }}}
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
