#!/usr/bin/env bash
set -euo pipefail
K=(kubectl --context kind-enterprise-k8s)
[[ -f aiops/Dockerfile ]]
# Do not interrupt active investigations; operator must inspect worker logs first.
read -r -p 'Confirm webhook queue is idle and no remediation is executing (type IDLE): ' answer
[[ "$answer" == IDLE ]]
VERSION=$("${K[@]}" version -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)["serverVersion"]["gitVersion"])')
docker build --platform linux/amd64 --build-arg KUBECTL_VERSION="$VERSION" -t logistics-aiops:1.1.0 aiops
archive=$(mktemp /tmp/aiops-image.XXXXXX.tar); trap 'rm -f "$archive"' EXIT
docker image save --platform linux/amd64 -o "$archive" logistics-aiops:1.1.0
kind load image-archive "$archive" --name enterprise-k8s
# Backup only deployment specifications (no Secret values are fetched).
backup="aiops/backup/monitoring-deployments-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup"
for d in dashboard webhook remediation; do "${K[@]}" get deployment "aiops-$d" -n aiops -o yaml > "$backup/$d.yaml"; done
"${K[@]}" apply --dry-run=server -f aiops/k8s/18-aiops-monitoring.yaml
# One atomic webhook pod-template patch adds the shared data PVC and new image.
"${K[@]}" patch deployment aiops-webhook -n aiops --type=strategic -p '{"spec":{"template":{"spec":{"containers":[{"name":"webhook","image":"logistics-aiops:1.1.0","volumeMounts":[{"name":"data","mountPath":"/app/aiops/data"}]}],"volumes":[{"name":"data","persistentVolumeClaim":{"claimName":"aiops-data"}}]}}}}'
"${K[@]}" rollout status deployment/aiops-webhook -n aiops --timeout=180s
for d in dashboard remediation; do
 "${K[@]}" set image deployment/aiops-$d -n aiops "$d=logistics-aiops:1.1.0"
 "${K[@]}" rollout status deployment/aiops-$d -n aiops --timeout=180s
done
"${K[@]}" apply -f aiops/k8s/18-aiops-monitoring.yaml
"${K[@]}" exec -n aiops deployment/aiops-webhook -- curl -fsS http://localhost:9105/metrics | grep '^aiops_metrics_storage_up '
