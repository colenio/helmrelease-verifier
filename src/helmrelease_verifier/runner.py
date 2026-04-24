from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from helmrelease_verifier.argo_backend import ArgoApplicationDiscovery, verify_target_argo_stub
from helmrelease_verifier.core_types import VerifyOutcome, VerifierError
from helmrelease_verifier.flux_backend import HelmReleaseDiscovery, verify_target
from helmrelease_verifier.helpers import _looks_like_regex, _matches_filter


def discover_targets(
  namespace_filters: tuple[str, ...],
  all_namespaces: bool,
  release_filter: str,
  controller_filters: tuple[str, ...],
) -> list[dict[str, str]]:
  if not all_namespaces and not namespace_filters:
    raise VerifierError("Discovery requires one of: --all-namespaces or --namespace")

  requested_controllers = [item.lower() for item in controller_filters] or ["flux"]
  use_cluster_listing = all_namespaces or any(_looks_like_regex(item) for item in namespace_filters)
  namespace_literals = [item for item in namespace_filters if not _looks_like_regex(item)]

  filtered: list[dict[str, str]] = []

  if "flux" in requested_controllers:
    discovered_flux = HelmReleaseDiscovery().list_helmreleases(
      namespaces=namespace_literals,
      all_namespaces=use_cluster_listing,
    )
    for item in discovered_flux:
      namespace = item["namespace"]
      name = item["release"]

      if all_namespaces:
        namespace_allowed = True
      else:
        namespace_allowed = any(_matches_filter(namespace, f) for f in namespace_filters)

      if not namespace_allowed:
        continue
      if release_filter and not _matches_filter(name, release_filter):
        continue

      filtered.append({"backend": "flux", "namespace": namespace, "name": name})

  if "argo" in requested_controllers:
    discovered_argo = ArgoApplicationDiscovery().list_applications(
      namespaces=namespace_literals,
      all_namespaces=use_cluster_listing,
    )
    for item in discovered_argo:
      namespace = item["namespace"]
      name = item["name"]

      if all_namespaces:
        namespace_allowed = True
      else:
        namespace_allowed = any(_matches_filter(namespace, f) for f in namespace_filters)

      if not namespace_allowed:
        continue
      if release_filter and not _matches_filter(name, release_filter):
        continue

      filtered.append({"backend": "argo", "namespace": namespace, "name": name})

  filtered.sort(key=lambda it: f"{it['backend']}/{it['namespace']}/{it['name']}")
  return filtered


def verify_target_for_plan(target: dict[str, Any]) -> VerifyOutcome:
  backend = str(target.get("backend", "flux"))
  namespace = str(target["namespace"])
  name = str(target["name"])

  if backend == "flux":
    return verify_target(
      namespace=namespace,
      release=name,
      expected_version=None,
      timeout_minutes=int(target["timeout_minutes"]),
      wait_timeout_seconds=int(target["wait_timeout_seconds"]),
      check_interval_seconds=int(target["check_interval_seconds"]),
      log_tail=int(target["log_tail"]),
    )

  if backend == "argo":
    return verify_target_argo_stub(namespace=namespace, application=name)

  raise VerifierError(f"Unsupported backend '{backend}' in dynamic plan")


def run_pytest_dynamic(
  targets: list[dict[str, str]],
  timeout_minutes: int,
  sweep_wait_seconds: int,
  check_interval_seconds: int,
  log_tail: int,
  parallel: int,
  html_report: str,
  junit_report: str,
) -> int:
  try:
    import pytest
  except ModuleNotFoundError as error:
    raise VerifierError("Missing dependency 'pytest'. Run with uv in this project.") from error

  with tempfile.TemporaryDirectory(prefix="helmrelease-verifier-") as temp_dir:
    temp_path = Path(temp_dir)
    plan_file = temp_path / "plan.json"

    run_targets = [
      {
        "backend": item["backend"],
        "namespace": item["namespace"],
        "name": item["name"],
        "timeout_minutes": timeout_minutes,
        "wait_timeout_seconds": sweep_wait_seconds,
        "check_interval_seconds": check_interval_seconds,
        "log_tail": log_tail,
      }
      for item in targets
    ]
    plan_file.write_text(json.dumps(run_targets), encoding="utf-8")

    env_name = "HELMRELEASE_VERIFIER_PLAN_PATH"
    old_env = os.environ.get(env_name)
    os.environ[env_name] = str(plan_file)

    args = [
      "-p",
      "helmrelease_verifier.pytest_plugin",
      "--pyargs",
      "helmrelease_verifier.pytest_flux",
      "-q",
      f"--html={html_report}",
      "--self-contained-html",
    ]
    if junit_report:
      args.append(f"--junitxml={junit_report}")
    if parallel > 1:
      args.extend(["-n", str(parallel)])

    try:
      return int(pytest.main(args))
    finally:
      if old_env is None:
        os.environ.pop(env_name, None)
      else:
        os.environ[env_name] = old_env
