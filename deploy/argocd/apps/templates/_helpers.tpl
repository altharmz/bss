{{/*
An image of make lab-build by digest (K-05), set by make lab-gitops and never in git: the
render fails without one, so a tag is never deployed. Usage: include "bss-lab-apps.image"
(list $ "bss").
*/}}
{{- define "bss-lab-apps.image" -}}
{{- $root := index . 0 -}}
{{- $name := index . 1 -}}
{{- $image := index $root.Values.images $name | default "" -}}
{{- if not (regexMatch "^[a-z0-9.:/-]+@sha256:[0-9a-f]{64}$" $image) -}}
{{- fail (printf "images.%s must be an image by digest (make lab-gitops sets it)" $name) -}}
{{- end -}}
{{- $image -}}
{{- end -}}
