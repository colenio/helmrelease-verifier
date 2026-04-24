from __future__ import annotations

from typing import Any

from helmrelease_verifier.core_types import TestCase, VerifyOutcome, VerifierError

ARGOAPP_GROUP = "argoproj.io"
ARGOAPP_PLURAL = "applications"
ARGOAPP_VERSIONS = ("v1alpha1",)


class ArgoApplicationDiscovery:
  def __init__(self) -> None:
    try:
      from kubernetes import client as k8s_client
      from kubernetes import config as k8s_config
      from kubernetes.client import ApiException as k8s_api_exception
    except ModuleNotFoundError as error:
      raise VerifierError(
        "Missing dependency 'kubernetes'. Install dependencies with uv sync or use uv run from this project."
      ) from error

    k8s_config.load_kube_config()
    self.custom_api = k8s_client.CustomObjectsApi()
    self.api_exception = k8s_api_exception

  def _extract_items(self, payload: dict[str, Any]) -> list[dict[str, str]]:
    items = payload.get("items", [])
    result: list[dict[str, str]] = []
    for item in items:
      metadata = item.get("metadata", {})
      namespace = str(metadata.get("namespace", ""))
      name = str(metadata.get("name", ""))
      if namespace and name:
        result.append({"namespace": namespace, "name": name})
    return result

  def list_applications(self, namespaces: list[str] | None = None, all_namespaces: bool = False) -> list[dict[str, str]]:
    last_error: Exception | None = None
    ns_list = namespaces or []

    for version in ARGOAPP_VERSIONS:
      try:
        if all_namespaces:
          payload = self.custom_api.list_cluster_custom_object(
            group=ARGOAPP_GROUP,
            version=version,
            plural=ARGOAPP_PLURAL,
          )
          return self._extract_items(payload)

        if not ns_list:
          return []

        result: list[dict[str, str]] = []
        for namespace in ns_list:
          payload = self.custom_api.list_namespaced_custom_object(
            group=ARGOAPP_GROUP,
            version=version,
            namespace=namespace,
            plural=ARGOAPP_PLURAL,
          )
          result.extend(self._extract_items(payload))
        return result
      except self.api_exception as error:
        if error.status != 404:
          raise
        last_error = error

    raise VerifierError(f"Unable to list Argo CD Applications (checked versions: {ARGOAPP_VERSIONS}): {last_error}")


def verify_target_argo_stub(namespace: str, application: str) -> VerifyOutcome:
  # TODO: Replace stub with real Argo CD verification:
  # 1) evaluate sync status, 2) evaluate health status, 3) include operation/hook results.
  message = (
    "Argo CD verification is currently a stub. "
    f"Discovered application {namespace}/{application}, but deep verification is not implemented yet."
  )
  return VerifyOutcome(
    exit_code=0,
    summary="argo stub",
    test_cases=[
      TestCase(
        name="argo.stub",
        status="passed",
        message=message,
        details=message,
      )
    ],
  )
