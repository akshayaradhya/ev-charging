# Local Kubernetes

Run the application in a disposable local [kind](https://kind.sigs.k8s.io/) cluster. You need Docker, kind, `kubectl`, `curl` and access to the Docker daemon. The manifests use local demo credentials and are intended for a trusted machine.

## Start the cluster

These commands create a cluster named `ev-charging-backend` and change the current Kubernetes context. Use a new cluster and check the context before applying the manifests.
Existing clusters and their data are not migrated or deleted.

```sh
kind create cluster --name ev-charging-backend
docker build -t ev-charging-backend:local .
kind load docker-image ev-charging-backend:local --name ev-charging-backend
docker pull postgres:16
docker pull rabbitmq:3.13-alpine
kind load docker-image postgres:16 rabbitmq:3.13-alpine --name ev-charging-backend
kubectl config current-context  # should be kind-ev-charging-backend
kubectl apply -f deploy/kubernetes/local/namespace.yaml
kubectl -n ev-charging-backend-local apply -f deploy/kubernetes/local/dependencies.yaml
kubectl -n ev-charging-backend-local apply -f deploy/kubernetes/local/database-setup.yaml
kubectl -n ev-charging-backend-local rollout status deployment/db --timeout=180s
kubectl -n ev-charging-backend-local rollout status deployment/rabbitmq --timeout=180s
kubectl -n ev-charging-backend-local wait --for=condition=complete job/database-ownership --timeout=180s
kubectl apply -k deploy/kubernetes/local
kubectl -n ev-charging-backend-local rollout status deployment/session --timeout=180s
kubectl -n ev-charging-backend-local rollout status deployment/activity --timeout=180s
kubectl -n ev-charging-backend-local rollout status statefulset/app --timeout=180s
kubectl -n ev-charging-backend-local rollout status deployment/publisher --timeout=180s
kubectl -n ev-charging-backend-local rollout status deployment/station-publisher --timeout=180s
kubectl -n ev-charging-backend-local rollout status deployment/activity-consumer --timeout=180s
```

The database setup job creates the service roles before the application starts. If it fails, inspect `kubectl -n ev-charging-backend-local logs job/database-ownership`.

## Run a charging session

In a separate terminal, check that `kubectl` is available and uses the `kind-ev-charging-backend` context, then leave this port forward running:

```sh
kubectl config current-context
kubectl -n ev-charging-backend-local port-forward --address 127.0.0.1 service/app 8000:8000
```

In the first terminal, register a station and activate the simulator's charging identifier. These commands assume a new local database.

```sh
curl -fsS -X POST http://127.0.0.1:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"k8s-demo-1","connectors":[1]}'
```

Activate the identifier:

```sh
curl -fsS -X PUT http://127.0.0.1:8000/charging-tags \
  -H 'Content-Type: application/json' \
  -d '{"id_tag":"DEMO","active":true,"expected_version":0}'
```

Run the simulator:

```sh
kubectl -n ev-charging-backend-local exec statefulset/app -- \
  python -m app.simulator --url ws://app:8000/ocpp --ocpp-identity k8s-demo-1 --hold 0 --session
```

Save the station ID from registration and the transaction ID printed by the simulator. Use them with the queries in the [README](../README.md). The session reports 3,500 Wh. Activity is processed asynchronously and may take time to appear.

**Repeat the demo:** Use a new station identity in the registration and charging session commands, or reuse a station with no active session. To reuse a station, skip registration and retrieve its ID with `curl -fsS http://127.0.0.1:8000/stations`.

The simulator uses connector `1` by default. When reusing a station, ensure that connector is registered, or pass another registered connector number with `--connector`.

If `DEMO` already exists, query it with `curl -fsS 'http://127.0.0.1:8000/charging-tags?id_tag=DEMO'`. If it is active, skip its creation. Otherwise, use its returned `version` as `expected_version` in the identifier command above to activate it.

## Inspect and test

```sh
kubectl -n ev-charging-backend-local get pods,pvc
kubectl -n ev-charging-backend-local logs statefulset/app
kubectl -n ev-charging-backend-local logs deployment/session
kubectl -n ev-charging-backend-local logs deployment/activity-consumer
```

To run the Kubernetes smoke test, use a disposable cluster. The test creates records and restarts the session service:

```sh
KUBE_CONTEXT=kind-ev-charging-backend tests/kubernetes-smoke.sh
```

## Teardown

When the cluster and its data are no longer needed, delete it:

```sh
kind delete cluster --name ev-charging-backend
```

This deletes the cluster and its local storage, including the demo database and queued events.
