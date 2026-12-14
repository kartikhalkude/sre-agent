"""Read-only pod tools, locked to one cluster and namespace by environment variables."""
import os

from mcp.server.mcpserver import MCPServer

import fixes
from gke import apps_api, core_api

mcp = MCPServer("k8s-tools")
NAMESPACE = os.getenv("K8S_NAMESPACE", "")


def api():
    return core_api(
        os.environ["GCP_PROJECT"], os.environ["GKE_LOCATION"], os.environ["GKE_CLUSTER"]
    )


def pod_rows(v1, namespace: str) -> list[dict]:
    rows = []
    for p in v1.list_namespaced_pod(namespace, _request_timeout=20).items:
        statuses = p.status.container_statuses or []
        waiting = [s.state.waiting.reason for s in statuses if s.state and s.state.waiting]
        rows.append({
            "pod": p.metadata.name,
            "status": waiting[0] if waiting else p.status.phase,
            "ready": f"{sum(s.ready for s in statuses)}/{len(p.spec.containers)}",
            "restarts": sum(s.restart_count for s in statuses),
        })
    return rows


@mcp.tool()
def list_pods() -> list[dict]:
    """Pods in the selected namespace with status, readiness and restarts."""
    return pod_rows(api(), NAMESPACE)


@mcp.tool()
def pod_logs(pod: str, container: str = "", lines: int = 50, previous: bool = False) -> str:
    """Recent logs of a pod. Set previous=True for the crashed container's logs."""
    return api().read_namespaced_pod_log(
        pod, NAMESPACE, container=container or None, previous=previous,
        tail_lines=max(1, min(lines, 200)), _request_timeout=20,
    ) or "(no log output)"


@mcp.tool()
def pod_events(pod: str) -> list[str]:
    """Kubernetes events for a pod (scheduling, image pull, probe failures)."""
    events = api().list_namespaced_event(
        NAMESPACE, field_selector=f"involvedObject.name={pod}", _request_timeout=20
    )
    return [f"{e.type} {e.reason}: {e.message}" for e in events.items][-30:]


@mcp.tool()
def list_deployments() -> list[dict]:
    """Deployments in the selected namespace with desired and ready replicas."""
    items = apps_api(
        os.environ["GCP_PROJECT"], os.environ["GKE_LOCATION"], os.environ["GKE_CLUSTER"]
    ).list_namespaced_deployment(NAMESPACE).items
    return [{"deployment": d.metadata.name, "desired": d.spec.replicas,
             "ready": (d.status and d.status.ready_replicas) or 0} for d in items]


@mcp.tool()
def propose_fix(action: str, name: str, reason: str, replicas: int = 1) -> str:
    """Ask the human to approve a fix. Changes nothing.
    action: scale_deployment, restart_deployment or delete_pod."""
    fixes.check(dict(os.environ), action, name, replicas)
    return "Proposal shown to the operator for approval. It has NOT been applied."


if __name__ == "__main__":
    mcp.run()