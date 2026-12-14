"""GKE access shared by the UI and the MCP server."""
import base64
import json
import os
import tempfile
from functools import lru_cache

import google.auth
from google.auth.transport.requests import Request
from google.cloud import container_v1
from kubernetes import client


def demo() -> bool:
    return os.getenv("DEMO_MODE") == "1"


# In memory only. The MCP server gets a copy through its environment.
DEMO_STATE: dict = json.loads(os.getenv("DEMO_STATE", "{}"))


def redis_replicas(namespace: str) -> int:
    return DEMO_STATE.get(namespace, 0)


class DemoApi:
    """Fake cluster: worker crashes until the redis deployment is scaled up."""

    def list_namespace(self, **_):
        return client.V1NamespaceList(items=[
            client.V1Namespace(metadata=client.V1ObjectMeta(name=n))
            for n in ("shop", "payments")])

    def _pod(self, name, restarts=0, reason=None):
        state = client.V1ContainerState(waiting=client.V1ContainerStateWaiting(
            reason=reason)) if reason else client.V1ContainerState()
        status = client.V1ContainerStatus(
            name="app", image="demo", image_id="demo", ready=not reason,
            restart_count=restarts, state=state)
        owner = client.V1OwnerReference(api_version="apps/v1", kind="ReplicaSet", name="rs", uid="1")
        return client.V1Pod(
            metadata=client.V1ObjectMeta(name=name, owner_references=[owner]),
            spec=client.V1PodSpec(containers=[client.V1Container(name="app")]),
            status=client.V1PodStatus(phase="Running", container_statuses=[status]))

    def list_namespaced_pod(self, namespace, **_):
        up = redis_replicas(namespace)
        pods = [self._pod(f"{namespace}-web-1"),
                self._pod(f"{namespace}-worker-1", 7, None if up else "CrashLoopBackOff")]
        pods += [self._pod(f"{namespace}-redis-{i + 1}") for i in range(up)]
        return client.V1PodList(items=pods)

    def read_namespaced_pod(self, name, namespace, **_):
        for pod in self.list_namespaced_pod(namespace).items:
            if pod.metadata.name == name:
                return pod
        raise ValueError(f"No pod '{name}' in {namespace}")

    def read_namespaced_pod_log(self, pod, namespace, **_):
        if "worker" not in pod:
            return "INFO ready"
        if redis_replicas(namespace):
            return "INFO connected to redis:6379"
        return "ERROR cannot connect to redis:6379: connection refused"

    def list_namespaced_event(self, namespace, field_selector="", **_):
        items = []
        if "worker" in field_selector and not redis_replicas(namespace):
            items = [client.CoreV1Event(
                metadata=client.V1ObjectMeta(name="e1"),
                involved_object=client.V1ObjectReference(),
                type="Warning", reason="BackOff",
                message="Back-off restarting failed container")]
        return client.CoreV1EventList(items=items)

    def list_namespaced_deployment(self, namespace, **_):
        wanted = {"web": 1, "worker": 1, "redis": redis_replicas(namespace)}
        return client.V1DeploymentList(items=[client.V1Deployment(
            metadata=client.V1ObjectMeta(name=name),
            spec=client.V1DeploymentSpec(
                replicas=count, selector=client.V1LabelSelector(),
                template=client.V1PodTemplateSpec()))
            for name, count in wanted.items()])

    def patch_namespaced_deployment_scale(self, name, namespace, body, **_):
        if name == "redis":
            DEMO_STATE[namespace] = body["spec"]["replicas"]

    def patch_namespaced_deployment(self, *args, **_):
        pass  # a restart changes nothing in the demo

    def delete_namespaced_pod(self, *args, **_):
        pass


def list_clusters(project: str) -> list[tuple[str, str]]:
    """(location, name) of every cluster in the project."""
    if demo():
        return [("asia-south1", "demo-cluster")]
    resp = container_v1.ClusterManagerClient().list_clusters(
        parent=f"projects/{project}/locations/-"
    )
    return sorted((c.location, c.name) for c in resp.clusters)


@lru_cache
def _endpoint(project: str, location: str, cluster: str) -> tuple[str, str]:
    c = container_v1.ClusterManagerClient().get_cluster(
        name=f"projects/{project}/locations/{location}/clusters/{cluster}"
    )
    with tempfile.NamedTemporaryFile(delete=False, suffix=".crt") as f:
        f.write(base64.b64decode(c.master_auth.cluster_ca_certificate))
    return f"https://{c.endpoint}", f.name


def core_api(project: str, location: str, cluster: str) -> client.CoreV1Api:
    if demo():
        return DemoApi()
    creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    creds.refresh(Request())  # tokens expire, so get a fresh one each time
    config = client.Configuration()
    config.host, config.ssl_ca_cert = _endpoint(project, location, cluster)
    api = client.ApiClient(config)
    api.set_default_header("Authorization", f"Bearer {creds.token}")
    return client.CoreV1Api(api)


def apps_api(project: str, location: str, cluster: str):
    if demo():
        return DemoApi()
    return client.AppsV1Api(core_api(project, location, cluster).api_client)