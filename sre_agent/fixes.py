"""The only changes that can be made. The model can propose them; only the UI applies them."""
from datetime import datetime, timezone

from gke import apps_api, core_api

ACTIONS = ("scale_deployment", "restart_deployment", "delete_pod")


def _target(scope):
    return scope["GCP_PROJECT"], scope["GKE_LOCATION"], scope["GKE_CLUSTER"]


def check(scope: dict, action: str, name: str, replicas: int = 1) -> None:
    """Raise ValueError if the fix isn't allowed."""
    ns = scope["K8S_NAMESPACE"]
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    if action == "delete_pod":
        pod = core_api(*_target(scope)).read_namespaced_pod(name, ns)
        if not pod.metadata.owner_references:
            raise ValueError("Pod has no controller, so it would not be recreated")
        return
    found = apps_api(*_target(scope)).list_namespaced_deployment(ns).items
    if name not in [d.metadata.name for d in found]:
        raise ValueError(f"No deployment '{name}' in {ns}")
    if action == "scale_deployment" and not 1 <= replicas <= 5:
        raise ValueError("replicas must be between 1 and 5")


def apply(scope: dict, action: str, name: str, replicas: int = 1) -> str:
    check(scope, action, name, replicas)  # state may have changed since the proposal
    ns = scope["K8S_NAMESPACE"]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if action == "delete_pod":
        core_api(*_target(scope)).delete_namespaced_pod(name, ns)
    elif action == "scale_deployment":
        apps_api(*_target(scope)).patch_namespaced_deployment_scale(
            name, ns, {"spec": {"replicas": replicas}})
    else:
        apps_api(*_target(scope)).patch_namespaced_deployment(name, ns, {"spec": {"template": {
            "metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": now}}}}})
    done = f"{action} {ns}/{name}" + (f" to {replicas}" if action == "scale_deployment" else "")
    print(f"{now} {scope['GKE_CLUSTER']} {done}")  # terminal only
    return done