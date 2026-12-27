#!/usr/bin/env bash
set -euo pipefail
K=(kubectl --context kind-enterprise-k8s)
read -r -p 'Confirm investigations and remediation are idle (type IDLE): ' answer
[[ "$answer" == IDLE ]]
"${K[@]}" delete -f aiops/k8s/18-aiops-monitoring.yaml --ignore-not-found
for d in webhook dashboard remediation; do
 "${K[@]}" set image deployment/aiops-$d -n aiops "$d=logistics-aiops:1.0.0"
 "${K[@]}" rollout status deployment/aiops-$d -n aiops --timeout=180s
done
# Extra webhook data mount is harmless and left intact. No PVCs are deleted.
