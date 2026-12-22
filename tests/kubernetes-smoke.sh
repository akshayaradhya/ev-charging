#!/usr/bin/env bash
# Exercise a running local demo; creates two stations and restarts the session service.
set -euo pipefail
: "${KUBE_CONTEXT:?Set KUBE_CONTEXT to the disposable local cluster context}"
kubectl_bin="${KUBECTL:-kubectl}"
namespace="ev-charging-backend-local"
kube=("$kubectl_bin" --context "$KUBE_CONTEXT" -n "$namespace")
for workload in deployment/db deployment/rabbitmq deployment/session deployment/activity \
    statefulset/app deployment/publisher deployment/station-publisher deployment/activity-consumer; do
    "${kube[@]}" rollout status "$workload" --timeout=180s
done
if ! output=$("${kube[@]}" exec statefulset/app -- python -m tests.kubernetes_smoke); then
    printf '%s\n' "$output" >&2
    exit 1
fi
printf '%s\n' "$output"
transaction_id=$(printf '%s\n' "$output" | sed -n 's/^COMPLETED_TRANSACTION=\([0-9][0-9]*\)$/\1/p')
if [[ ! "$transaction_id" =~ ^[0-9]+$ ]]; then
    printf 'Missing completed transaction ID from smoke test\n' >&2
    exit 1
fi
"${kube[@]}" rollout restart deployment/session
"${kube[@]}" rollout status deployment/session --timeout=180s
"${kube[@]}" exec statefulset/app -- python -m tests.kubernetes_smoke --verify-transaction "$transaction_id"
