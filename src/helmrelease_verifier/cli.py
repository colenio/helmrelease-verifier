from __future__ import annotations

from pathlib import Path

import click

from helmrelease_verifier.argo_backend import verify_target_argo_stub
from helmrelease_verifier.core_types import TestCase, VerifyOutcome, VerifierError
from helmrelease_verifier.flux_backend import run_flux_single
from helmrelease_verifier.helpers import (
  _chart_version,
  _find_condition,
  _looks_like_regex,
  _resolve_output_for_single,
  _resolve_outputs_for_pytest,
  _write_junit,
)
from helmrelease_verifier.runner import (
  discover_targets as discover_controller_targets,
  run_pytest_dynamic,
  verify_target_for_plan,
)


def _current_kube_namespace() -> str:
  try:
    from kubernetes import config as k8s_config
  except ModuleNotFoundError as error:
    raise VerifierError(
      "Missing dependency 'kubernetes'. Install dependencies with uv sync or use uv run from this project."
    ) from error

  try:
    _, active_context = k8s_config.list_kube_config_contexts()
  except Exception as error:
    raise click.ClickException(f"Unable to resolve current kube context namespace: {error}") from error

  context = (active_context or {}).get("context", {})
  namespace = str(context.get("namespace", "")).strip()
  return namespace or "default"


def run(
  namespace: str,
  release: str,
  expected_version: str | None,
  timeout_minutes: int,
  wait_timeout_seconds: int | None,
  check_interval_seconds: int,
  log_tail: int,
  junit_file: str,
) -> int:
  return run_flux_single(
    namespace=namespace,
    release=release,
    expected_version=expected_version,
    timeout_minutes=timeout_minutes,
    wait_timeout_seconds=wait_timeout_seconds,
    check_interval_seconds=check_interval_seconds,
    log_tail=log_tail,
    junit_file=junit_file,
  )


def discover_targets(
  namespace_filters: tuple[str, ...],
  all_namespaces: bool,
  release_filter: str,
  controller_filters: tuple[str, ...],
) -> list[dict[str, str]]:
  return discover_controller_targets(
    namespace_filters=namespace_filters,
    all_namespaces=all_namespaces,
    release_filter=release_filter,
    controller_filters=controller_filters,
  )


def _run_pytest_dynamic(
  targets: list[dict[str, str]],
  timeout_minutes: int,
  sweep_wait_seconds: int,
  check_interval_seconds: int,
  log_tail: int,
  parallel: int,
  html_report: str,
  junit_report: str,
) -> int:
  return run_pytest_dynamic(
    targets=targets,
    timeout_minutes=timeout_minutes,
    sweep_wait_seconds=sweep_wait_seconds,
    check_interval_seconds=check_interval_seconds,
    log_tail=log_tail,
    parallel=parallel,
    html_report=html_report,
    junit_report=junit_report,
  )


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
def main() -> None:
  """HelmRelease verifier CLI."""


@main.command("verify")
@click.option(
  "--namespace",
  "namespaces",
  "-n",
  multiple=True,
  help="Namespace or namespace filter (repeatable, exact or regex). Defaults to current kube context namespace.",
)
@click.option(
  "--release",
  "release",
  "-r",
  default="",
  help="Release name (single mode) or filter (discovery mode). Omit to match all targets.",
)
@click.option("--expected-version", "expected_version", "-e", default="", help="Expected chart version (single mode)")
@click.option("--timeout-minutes", "timeout_minutes", "-t", default=15, show_default=True, type=int)
@click.option(
  "--sweep-wait-seconds",
  "sweep_wait_seconds",
  "-w",
  default=0,
  show_default=True,
  type=int,
  help="Max wait per release in pytest sweep mode (0 = do not wait)",
)
@click.option(
  "--check-interval-seconds",
  "check_interval_seconds",
  "-i",
  default=15,
  show_default=True,
  type=int,
)
@click.option("--log-tail", "log_tail", "-l", default=200, show_default=True, type=int)
@click.option(
  "--output",
  "outputs",
  "-o",
  multiple=True,
  help="Output file(s). Single mode: only .xml. Discovery mode: .html and/or .xml.",
)
@click.option("--all-namespaces", "all_namespaces", "-A", is_flag=True, help="Discover releases in all namespaces")
@click.option("--parallel", "parallel", "-P", default=1, show_default=True, type=int, help="Parallel workers for discovery mode")
@click.option(
  "--controller",
  "controllers",
  "-c",
  multiple=True,
  default=("flux",),
  show_default=True,
  type=click.Choice(["flux", "argo"], case_sensitive=False),
  help="Controller backend to verify (repeatable)",
)
def verify(
  namespaces: tuple[str, ...],
  release: str,
  expected_version: str,
  timeout_minutes: int,
  sweep_wait_seconds: int,
  check_interval_seconds: int,
  log_tail: int,
  outputs: tuple[str, ...],
  all_namespaces: bool,
  parallel: int,
  controllers: tuple[str, ...],
) -> None:
  normalized_controllers = tuple(item.lower() for item in controllers)
  effective_namespaces = namespaces

  if not all_namespaces and not effective_namespaces:
    default_namespace = _current_kube_namespace()
    effective_namespaces = (default_namespace,)
    click.echo(f"Using current kube context namespace '{default_namespace}'")

  single_mode = (
    bool(release)
    and not _looks_like_regex(release)
    and not all_namespaces
    and len(normalized_controllers) == 1
    and len(effective_namespaces) == 1
    and not _looks_like_regex(effective_namespaces[0])
  )

  if single_mode:
    controller = normalized_controllers[0]
    junit_file = _resolve_output_for_single(outputs)

    if controller == "flux":
      exit_code = run(
        namespace=effective_namespaces[0],
        release=release,
        expected_version=expected_version or None,
        timeout_minutes=timeout_minutes,
        wait_timeout_seconds=None,
        check_interval_seconds=check_interval_seconds,
        log_tail=log_tail,
        junit_file=junit_file,
      )
    else:
      if expected_version:
        click.echo("Ignoring --expected-version for Argo CD stub mode")
      outcome = verify_target_argo_stub(namespace=effective_namespaces[0], application=release)
      if junit_file:
        junit_path = Path(junit_file)
        _write_junit(junit_path, f"argoapp.{release}", outcome.test_cases)
        print(f"Wrote JUnit report to {junit_path}")
      exit_code = outcome.exit_code
  else:
    html_report, junit_report = _resolve_outputs_for_pytest(outputs)

    targets = discover_targets(
      namespace_filters=effective_namespaces,
      all_namespaces=all_namespaces,
      release_filter=release,
      controller_filters=normalized_controllers,
    )

    if not targets:
      raise click.ClickException("No targets matched the given selectors")

    click.echo(f"Discovered {len(targets)} helm releases matching the given selectors. Starting verification...")
    exit_code = _run_pytest_dynamic(
      targets=targets,
      timeout_minutes=timeout_minutes,
      sweep_wait_seconds=sweep_wait_seconds,
      check_interval_seconds=check_interval_seconds,
      log_tail=log_tail,
      parallel=parallel,
      html_report=html_report,
      junit_report=junit_report,
    )

  raise SystemExit(exit_code)


if __name__ == "__main__":
  main()
