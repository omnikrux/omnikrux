{{- define "omnikrux.name" -}}{{ .Release.Name }}-omnikrux{{- end -}}
{{- define "omnikrux.labels" -}}
app.kubernetes.io/name: omnikrux
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "omnikrux.secretName" -}}{{ .Values.existingJoinKeySecret | default (printf "%s-join-key" (include "omnikrux.name" .)) }}{{- end -}}
{{/* Non-empty when the render reaches a cluster: lookup answers nothing under `helm template`.
The default ServiceAccount exists in every namespace; a namespace that `--create-namespace` has
not made yet is caught by kube-system. */}}
{{- define "omnikrux.clusterReachable" -}}
{{- if lookup "v1" "ServiceAccount" .Release.Namespace "default" }}yes
{{- else if lookup "v1" "Namespace" "" "kube-system" }}yes
{{- end }}
{{- end -}}
{{/* Rolls every pod when joinKey changes, so the hub and its apps never hold different keys. */}}
{{- define "omnikrux.keyChecksum" -}}
{{- if .Values.joinKey }}
annotations: {checksum/join-key: {{ sha256sum .Values.joinKey }}}
{{- else if .Values.joinKeyVersion }}
annotations: {checksum/join-key: {{ .Values.joinKeyVersion | toString | sha256sum }}}
{{- end }}
{{- end -}}
{{/* Restart a process that stopped answering (a wedged event loop); readiness only takes it
out of the Service. Call with dict "live" (the health URL) and "ready" (what readiness asks);
liveness stays on the health URL, so a broken database never restarts a pod in a loop. */}}
{{- define "omnikrux.probes" -}}
readinessProbe:
  exec: {command: [python, -c, "import urllib.request; urllib.request.urlopen('{{ .ready }}')"]}
  periodSeconds: 10
# Liveness starts counting only once the app answered: a long migration at start (a big audit
# table) is never killed halfway into a crash loop. Up to 20 minutes to start.
startupProbe:
  exec: {command: [python, -c, "import urllib.request; urllib.request.urlopen('{{ .live }}', timeout=10)"]}
  periodSeconds: 10
  timeoutSeconds: 15
  failureThreshold: 120
livenessProbe:
  exec: {command: [python, -c, "import urllib.request; urllib.request.urlopen('{{ .live }}', timeout=10)"]}
  periodSeconds: 20
  timeoutSeconds: 15
  failureThreshold: 6
{{- end -}}
{{/* The apps that join the hub, each with its own join key. */}}
{{- define "omnikrux.appPorts" -}}{"kubernetes": 8082, "monitoring": 8083, "email": 8084, "calendar": 8085, "infra": 8086, "compliance": 8087, "secops": 8088, "assistant": 8089, "agents": 8090}{{- end -}}
{{- define "omnikrux.appIds" -}}{{ include "omnikrux.appPorts" . | fromJson | keys | sortAlpha | join " " }}{{- end -}}
{{/* The apps whose join key must exist: every one, but the agent terminal only when it is on,
so an install that does not use it needs nothing new in its own Secret. */}}
{{- define "omnikrux.joinIds" -}}
{{- $ids := splitList " " (include "omnikrux.appIds" .) -}}
{{- if not .Values.agents.enabled }}{{ $ids = without $ids "agents" }}{{ end -}}
{{ join " " $ids }}
{{- end -}}
{{/* The hub's environment: every app's join key (the key tells the hub which app calls). */}}
{{- define "omnikrux.hubJoinKeys" -}}
{{- range $id := splitList " " (include "omnikrux.joinIds" .) }}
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
{{/* Extra environment variables: the global `extraEnv` map, then the app's own (it wins). */}}
{{- define "omnikrux.extraEnv" -}}
{{- $all := merge (dict) (index . 1 | default dict) (index . 0 | default dict) -}}
{{- range $k, $v := $all }}
- name: {{ $k }}
  value: {{ $v | toString | quote }}
{{- end }}
{{- end -}}
