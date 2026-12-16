# Local Kubernetes demo

This is a disposable, single-node **local** deployment for exploring the existing product workflow. It is not a production deployment or a cloud deployment. It uses the same application image, migrations, PostgreSQL and RabbitMQ as the Compose demo, with separate local storage. It requires Docker, [kind](https://kind.sigs.k8s.io/docs/user/quick-start/) and `kubectl` with a compatible Kubernetes version. The examples use a dedicated cluster named `ev-charging`; use only a cluster you intend to modify.

## Create and start

The commands create a cluster and change the current kubectl context. Check `kubectl config current-context` before applying or deleting anything. The manifests contain local-only demonstration credentials; they are not secrets. All services are `ClusterIP`. Access the unauthenticated, unencrypted API only through a loopback-bound port forward on a trusted machine.

If upgrading an earlier version of these local manifests where the gateway StatefulSet uses `serviceName: app`, delete that StatefulSet before applying the new manifests: `kubectl -n ev-charging-local delete statefulset app --cascade=foreground`. Kubernetes does not allow changing its `serviceName` in place. This disconnects chargers and the gateway is unavailable until reapplied; it does not delete the database or broker claims. Verify the cluster context first and do not force-delete the Pod.

```sh
kind create cluster --name ev-charging
docker build -t ev-charging-platform:local .
kind load docker-image ev-charging-platform:local --name ev-charging
# Load the pinned major-version dependency images; the cluster may otherwise pull them.
docker pull postgres:16
docker pull rabbitmq:3.13-alpine
kind load docker-image postgres:16 rabbitmq:3.13-alpine --name ev-charging
kubectl config current-context  # should be kind-ev-charging
kubectl apply -f deploy/kubernetes/local/namespace.yaml
kubectl -n ev-charging-local apply -f deploy/kubernetes/local/dependencies.yaml
kubectl -n ev-charging-local apply -f deploy/kubernetes/local/database-setup.yaml
kubectl -n ev-charging-local rollout status deployment/db --timeout=180s
kubectl -n ev-charging-local rollout status deployment/rabbitmq --timeout=180s
kubectl -n ev-charging-local wait --for=condition=complete job/database-ownership --timeout=180s
kubectl apply -k deploy/kubernetes/local
kubectl -n ev-charging-local rollout status deployment/session --timeout=180s
kubectl -n ev-charging-local rollout status deployment/activity --timeout=180s
kubectl -n ev-charging-local rollout status statefulset/app --timeout=180s
kubectl -n ev-charging-local rollout status deployment/publisher --timeout=180s
kubectl -n ev-charging-local rollout status deployment/station-publisher --timeout=180s
kubectl -n ev-charging-local rollout status deployment/activity-consumer --timeout=180s
kubectl -n ev-charging-local get pods,pvc
```

The `database-ownership` Job creates local service roles, sets their passwords and assigns any existing service tables before application workloads are started. It also resets passwords for existing roles, so stop workloads before rerunning it. The Job is applied separately from the workload manifests so its completed, immutable Pod template can be replaced deliberately. The HTTP processes run service-owned migrations at startup; the activity consumer also runs the activity migrations. Advisory locks serialize migrations for each service. This is not a production migration rollout. If setup fails, inspect `kubectl -n ev-charging-local logs job/database-ownership`; if a pod remains in `CrashLoopBackOff`, inspect its logs and events.

For an existing local deployment upgrading from the shared database user, or when changing the setup Job or database credentials, first load the new image into kind. Make sure the passwords in the setup Job and workload manifests match. Stop all application workloads before rerunning setup and applying the workloads. Verify the context and preserve or back up any data that matters. The following commands interrupt connected chargers and leave database and broker volumes intact:

```sh
kubectl -n ev-charging-local scale statefulset/app --replicas=0 --timeout=180s
kubectl -n ev-charging-local scale deployment/session deployment/activity deployment/publisher deployment/station-publisher deployment/activity-consumer --replicas=0 --timeout=180s
kubectl -n ev-charging-local delete job/database-ownership --ignore-not-found
kubectl -n ev-charging-local apply -f deploy/kubernetes/local/database-setup.yaml
kubectl -n ev-charging-local wait --for=condition=complete job/database-ownership --timeout=180s
kubectl apply -k deploy/kubernetes/local
```

The final apply restores the declared replica counts and installs the service-specific credentials. Check the rollout statuses listed above. The Job is not automatically rerun when its manifest changes or a database volume is replaced; use the same stop-and-rerun procedure before starting workloads against the changed configuration or replacement database. Applying the workload manifests alone does not update the Job or the database passwords.

The broker uses a stable pod hostname matching its RabbitMQ node name, and has a 512 MiB memory limit with reduced Erlang schedulers for the local cluster. The selected limits are demo settings, not capacity recommendations. When rebuilding the same `:local` image tag, load it into kind again and explicitly restart the application workloads; applying unchanged manifests alone does not replace running containers. Stop the gateway first, wait for the upgraded activity consumer, then update the session service and restart the gateway. This interrupts connected chargers and prevents new starts while the gateway and session service use different versions. Do not send requests directly to the session service during the upgrade.

```sh
kubectl -n ev-charging-local scale statefulset/app --replicas=0 --timeout=180s
kubectl -n ev-charging-local rollout restart deployment/activity-consumer
kubectl -n ev-charging-local rollout status deployment/activity-consumer --timeout=180s
kubectl -n ev-charging-local rollout restart deployment/session deployment/activity deployment/publisher deployment/station-publisher
kubectl -n ev-charging-local rollout status deployment/session --timeout=180s
kubectl -n ev-charging-local scale statefulset/app --replicas=1
kubectl -n ev-charging-local rollout status statefulset/app --timeout=180s
```

In a separate terminal, make sure `kubectl` is available and points to the same cluster. Environment variables set in the first terminal, including changes to `PATH` and `KUBECONFIG`, are not automatically copied to a new terminal. If you added a directory containing `kubectl` to `PATH`, export that same directory again; if you chose a separate kubeconfig, export its path again. For example, **only if** you installed `kubectl` in `/tmp/ev-k8s-tools` and created the cluster with `/tmp/ev-charging-demo-kubeconfig`:

```sh
export PATH="/tmp/ev-k8s-tools:$PATH"
export KUBECONFIG=/tmp/ev-charging-demo-kubeconfig
kubectl version --client
kubectl config current-context  # should be kind-ev-charging
```

Otherwise, keep your existing `PATH` and kubeconfig settings and run the last two commands above to check them. If `kubectl` is not found, check that its binary is still installed in the directory on `PATH`; files in `/tmp` can be removed between sessions. If the context differs, select the intended kubeconfig or context before continuing.

In that terminal, bind the gateway to localhost and leave the command running:

```sh
kubectl -n ev-charging-local port-forward --address 127.0.0.1 service/app 8000:8000
```

Return to the first terminal for the commands below. If port 8000 is occupied, use `18000:8000` in the port-forward command and replace port `8000` with `18000` in the local `curl` and browser URLs. The port inside the cluster stays `8000`.

## Run and inspect the workflows

Register a new OCPP identity and save the returned station UUID. Identities are unique, so choose a new one on each run or reuse the registration. The tag command below creates `DEMO` on a fresh database; if it already exists, query `GET /charging-tags?id_tag=DEMO` and use its current `version` as `expected_version` when changing it.

```sh
curl -sS -X POST http://127.0.0.1:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"k8s-demo-1","connectors":[1]}'
curl -sS -X PUT http://127.0.0.1:8000/charging-tags \
  -H 'Content-Type: application/json' \
  -d '{"id_tag":"DEMO","active":true,"expected_version":0}'
kubectl -n ev-charging-local exec statefulset/app -- \
  python -m app.simulator --url ws://app:8000/ocpp --ocpp-identity k8s-demo-1 --hold 0 --session
```

Use the printed transaction ID and station UUID in the [README queries](../README.md). A completed session should report 3,500 Wh. The activity projection may lag. To demonstrate an interruption, register a different identity and run:

```sh
kubectl -n ev-charging-local exec statefulset/app -- \
  python -m app.simulator --url ws://app:8000/ocpp --ocpp-identity REPLACE_WITH_IDENTITY --session --disconnect-after-start
```

After processing, query the station, its sessions and activity. The station is disconnected, and the accepted session remains active: a disconnect is not evidence that charging stopped. The activity view is asynchronous and not authoritative session state.

For a repeatable smoke check of the running deployment, run the command below from the repository root. It creates two uniquely named stations and sessions, checks the gateway's headless Pod DNS and activity, and restarts the session service to verify the completed session survives. It leaves those records in the database and temporarily interrupts session-service requests. Use only a disposable local cluster. GitHub Actions runs the same check in a fresh kind cluster.

```sh
KUBE_CONTEXT=kind-ev-charging tests/kubernetes-smoke.sh
```

## Observe and restart

```sh
kubectl -n ev-charging-local get pods,pvc
kubectl -n ev-charging-local logs statefulset/app
kubectl -n ev-charging-local logs deployment/session
kubectl -n ev-charging-local logs deployment/publisher
kubectl -n ev-charging-local logs deployment/activity-consumer
kubectl -n ev-charging-local describe pod REPLACE_WITH_POD_NAME
kubectl -n ev-charging-local rollout restart deployment/session
kubectl -n ev-charging-local rollout status deployment/session --timeout=180s
```

After restarting the session service, query the completed session again. This checks that the record survived that process restart; it is not a database failure, backup or disaster recovery test. Session, gateway and activity API readiness check their database; they do not establish that all dependencies or the event path are healthy. The broker readiness check pings its Erlang node; it does not establish that events reach the activity view. Publishers and the consumer have no application-level health probe, so a Running pod does not prove events are flowing. Inspect logs and activity when investigating. There are no liveness probes, autoscaling or monitoring in this demo.

The gateway StatefulSet has one replica and one server process. The headless `app-headless` Service supplies its Pod DNS identity; the `app` Service remains the client endpoint. The StatefulSet's stable identity helps avoid overlapping replacement pods during normal controller operations, but it is not a distributed connection lock or a guarantee against overlap under force deletion, partitions or manual intervention. Do not scale it, force-delete its pod, or run another gateway against the same data. A gateway restart interrupts WebSockets and startup changes previously connected stations to `unknown`; it does not complete sessions. See [station decisions](first-slice.md) and [Kubernetes StatefulSet guarantees](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/).

PostgreSQL and RabbitMQ each use a single local persistent volume claim and a single replica. Recreate deployments prevent normal rollout overlap but offer no availability or fencing guarantee. Their storage persists across ordinary pod replacement while the cluster and claims remain, subject to the local storage provider; it is not a backup. No broker restart or storage-loss guarantee is established. Deleting the namespace removes its PVCs and may delete their backing data. Deleting the kind cluster destroys its node and local volumes. Never use these demo credentials or manifests for a shared or public environment.

## Teardown

After verifying the context, `kubectl delete -k deploy/kubernetes/local` deletes the namespace and its claims, potentially permanently deleting the demo database and queued messages. `kind delete cluster --name ev-charging` deletes the entire named cluster and its local storage. Use these only when the data and cluster are disposable. To preserve data between runs, leave the cluster and claims intact; stopping Docker affects all local containers and is not required by this guide.
