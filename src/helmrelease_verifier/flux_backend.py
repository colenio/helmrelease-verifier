from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from helmrelease_verifier.core_types import TestCase, VerifyOutcome, VerifierError
from helmrelease_verifier.helpers import _chart_version, _find_condition, _is_suspended, _write_junit

HELMRELEASE_GROUP = "helm.toolkit.fluxcd.io"
HELMRELEASE_PLURAL = "helmreleases"
HELMRELEASE_VERSIONS = ("v2", "v2beta2", "v2beta1")


class HelmReleaseApi:
  def __init__(self, namespace: str) -> None:
    try:
      from kubernetes import client as k8s_client
      from kubernetes import config as k8s_config
      from kubernetes.client import ApiException as k8s_api_exception
    except ModuleNotFoundError as error:
      raise VerifierError(
        "Missing dependency 'kubernetes'. Install dependencies with uv sync or use uv run from this project."
      ) from error

    k8s_config.load_kube_config()
    self.namespace = namespace
    self.custom_api = k8s_client.CustomObjectsApi()
    self.core_api = k8s_client.CoreV1Api()
    self.api_exception = k8s_api_exception

  def get_helmrelease(self, release: str) -> dict[str, Any]:
    last_error: Exception | None = None
    for version in HELMRELEASE_VERSIONS:
      try:
        return self.custom_api.get_namespaced_custom_object(
          group=HELMRELEASE_GROUP,
          version=version,
          namespace=self.namespace,
          plural=HELMRELEASE_PLURAL,
          name=release,
        )
      except self.api_exception as error:
        if error.status != 404:
          raise
        last_error = error
    raise VerifierError(f"HelmRelease {release} not found in namespace {self.namespace}: {last_error}")

  def collect_test_pod_cases(self, release: str, log_tail: int) -> list[TestCase]:
    selector = f"app.kubernetes.io/instance={release}"
    pods = self.core_api.list_namespaced_pod(namespace=self.namespace, label_selector=selector).items
    test_cases: list[TestCase] = []

    if not pods:
      print(f"No pods found for release {release} in namespace {self.namespace}")
      return test_cases

    for pod in pods:
      pod_name = pod.metadata.name or ""
      labels = pod.metadata.labels or {}
      job_name = labels.get("job-name", "")

      is_test_pod = "test" in pod_name.lower() or "test" in job_name.lower()
      if not is_test_pod:
        continue

      phase = (pod.status.phase or "Unknown") if pod.status else "Unknown"
      print(f"--- Helm test pod: {pod_name} (phase={phase}, job={job_name})")

      logs: list[str] = []
      containers = pod.spec.containers if pod.spec and pod.spec.containers else []
      for container in containers:
        container_name = container.name
        try:
          chunk = self.core_api.read_namespaced_pod_log(
            name=pod_name,
            namespace=self.namespace,
            container=container_name,
            tail_lines=log_tail,
          )
          if chunk:
            logs.append(f"[container={container_name}]\\n{chunk.rstrip()}")
        except self.api_exception as error:
          logs.append(f"[container={container_name}] unable to read logs: {error}")

      joined_logs = "\\n\\n".join(logs).strip()
      if joined_logs:
        print(joined_logs)
      else:
        print(f"No logs available for {pod_name}")

      status = "failed" if phase in {"Failed", "Unknown"} else "passed"
      test_cases.append(
        TestCase(
          name=f"pod.{pod_name}",
          status=status,
          message=f"phase={phase}",
          details=joined_logs,
        )
      )

    if not test_cases:
      print(f"No explicit test pods found for release {release}")

    return test_cases


class HelmReleaseDiscovery:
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
        result.append({"namespace": namespace, "release": name})
    return result

  def list_helmreleases(self, namespaces: list[str] | None = None, all_namespaces: bool = False) -> list[dict[str, str]]:
    last_error: Exception | None = None
    ns_list = namespaces or []

    for version in HELMRELEASE_VERSIONS:
      try:
        if all_namespaces:
          payload = self.custom_api.list_cluster_custom_object(
            group=HELMRELEASE_GROUP,
            version=version,
            plural=HELMRELEASE_PLURAL,
          )
          return self._extract_items(payload)

        if not ns_list:
          return []

        result: list[dict[str, str]] = []
        for namespace in ns_list:
          payload = self.custom_api.list_namespaced_custom_object(
            group=HELMRELEASE_GROUP,
            version=version,
            namespace=namespace,
            plural=HELMRELEASE_PLURAL,
          )
          result.extend(self._extract_items(payload))
        return result
      except self.api_exception as error:
        if error.status != 404:
          raise
        last_error = error

    raise VerifierError(f"Unable to list HelmReleases (checked versions: {HELMRELEASE_VERSIONS}): {last_error}")


def _verify_release(
  api: HelmReleaseApi,
  release: str,
  expected_version: str | None,
  timeout_minutes: int,
  wait_timeout_seconds: int | None,
  check_interval_seconds: int,
  log_tail: int,
) -> tuple[int, str, list[TestCase]]:
  timeout_seconds = timeout_minutes * 60 if wait_timeout_seconds is None else max(wait_timeout_seconds, 0)

  def read_state() -> tuple[dict[str, Any], str, str]:
    helmrelease = api.get_helmrelease(release)
    ready = _find_condition(helmrelease, "Ready")
    ready_status = str(ready.get("status", "")) if ready else ""
    version = _chart_version(helmrelease)
    return helmrelease, ready_status, version

  if timeout_seconds == 0:
    print(f"Checking current state for {release} without waiting")
    helmrelease, ready_status, version = read_state()
    version_matches = expected_version is None or version == expected_version
    if ready_status != "True" or not version_matches:
      message = (
        f"current state ready={ready_status} current-version={version}"
        + (f" expected-version={expected_version}" if expected_version else "")
      )
      return 1, message, [TestCase(name="flux.readiness", status="failed", message=message)]
  else:
    elapsed = 0
    print(
      f"Waiting for up to {timeout_seconds} seconds for deployment of "
      f"{release}"
      + (f" with version {expected_version}" if expected_version else "")
    )

    while True:
      helmrelease, ready_status, version = read_state()

      version_matches = expected_version is None or version == expected_version
      if ready_status == "True" and version_matches:
        break

      if _is_suspended(helmrelease):
        print("Failure: HelmRelease is suspended. No deployment will be performed")
        return 1, "release suspended", [TestCase(name="flux.readiness", status="failed", message="release suspended")]

      if elapsed >= timeout_seconds:
        print(
          "Failure: Release was not performed in time "
          f"(ready={ready_status}, current-version={version})"
        )
        return 1, f"timeout ready={ready_status} current-version={version}", [
          TestCase(
            name="flux.readiness",
            status="failed",
            message=f"timeout ready={ready_status} current-version={version}",
          )
        ]

      print(
        f"Waiting {check_interval_seconds} seconds "
        f"(ready={ready_status}, current-version={version}, elapsed={elapsed}s)"
      )
      time.sleep(check_interval_seconds)
      elapsed += check_interval_seconds

  print(
    "Success: Flux reports HelmRelease is Ready and version "
    + (
      f"{version} matches expected {expected_version}"
      if expected_version
      else f"{version} is deployed"
    )
  )

  test_cases: list[TestCase] = []
  test_condition = _find_condition(helmrelease, "TestSuccess")

  if test_condition is None:
    message = "No explicit Flux TestSuccess condition found. Continuing without test gate."
    print(message)
    test_cases.append(TestCase(name="flux.testcondition", status="passed", message=message))
    exit_code = 0
  else:
    test_status = str(test_condition.get("status", ""))
    test_reason = str(test_condition.get("reason", ""))
    test_message = str(test_condition.get("message", ""))

    if test_status == "True":
      print(f"Success: Flux Helm tests succeeded (reason={test_reason})")
      if test_message:
        print(f"Helm test message: {test_message}")
      test_cases.append(
        TestCase(
          name="flux.testcondition",
          status="passed",
          message=test_message or f"reason={test_reason}",
        )
      )
      exit_code = 0
    else:
      print(f"Failure: Flux Helm tests failed (reason={test_reason})")
      if test_message:
        print(f"Helm test message: {test_message}")
      test_cases.append(
        TestCase(
          name="flux.testcondition",
          status="failed",
          message=test_message or f"reason={test_reason}",
          details=test_message or f"reason={test_reason}",
        )
      )
      exit_code = 1

  pod_cases = api.collect_test_pod_cases(release, log_tail=log_tail)
  test_cases.extend(pod_cases)

  if exit_code != 0:
    return exit_code, "flux test condition failed", test_cases

  if any(case.status == "failed" for case in pod_cases):
    print("Failure: One or more Helm test pods are in failed state")
    return 1, "one or more helm test pods failed", test_cases

  return 0, "ok", test_cases


def verify_target(
  namespace: str,
  release: str,
  expected_version: str | None,
  timeout_minutes: int,
  wait_timeout_seconds: int | None,
  check_interval_seconds: int,
  log_tail: int,
) -> VerifyOutcome:
  api = HelmReleaseApi(namespace=namespace)
  exit_code, summary, test_cases = _verify_release(
    api=api,
    release=release,
    expected_version=expected_version,
    timeout_minutes=timeout_minutes,
    wait_timeout_seconds=wait_timeout_seconds,
    check_interval_seconds=check_interval_seconds,
    log_tail=log_tail,
  )
  return VerifyOutcome(exit_code=exit_code, summary=summary, test_cases=test_cases)


def run_flux_single(
  namespace: str,
  release: str,
  expected_version: str | None,
  timeout_minutes: int,
  wait_timeout_seconds: int | None,
  check_interval_seconds: int,
  log_tail: int,
  junit_file: str,
) -> int:
  outcome = verify_target(
    namespace=namespace,
    release=release,
    expected_version=expected_version,
    timeout_minutes=timeout_minutes,
    wait_timeout_seconds=wait_timeout_seconds,
    check_interval_seconds=check_interval_seconds,
    log_tail=log_tail,
  )

  if junit_file:
    junit_path = Path(junit_file)
    _write_junit(junit_path, f"helmrelease.{release}", outcome.test_cases)
    print(f"Wrote JUnit report to {junit_path}")

  return outcome.exit_code
