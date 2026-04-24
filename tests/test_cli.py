from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from click.testing import CliRunner
from helmrelease_verifier import cli
from helmrelease_verifier import pytest_plugin


def test_find_condition_returns_match() -> None:
  payload = {
    "status": {
      "conditions": [
        {"type": "Ready", "status": "True"},
        {"type": "TestSuccess", "status": "True", "reason": "TestSucceeded"},
      ]
    }
  }

  result = cli._find_condition(payload, "TestSuccess")

  assert result is not None
  assert result["status"] == "True"


def test_chart_version_uses_first_history_item() -> None:
  payload = {"status": {"history": [{"chartVersion": "1.2.3"}]}}

  assert cli._chart_version(payload) == "1.2.3"


def test_write_junit_contains_failure(tmp_path: Path) -> None:
  junit_file = tmp_path / "TEST-helmrelease.xml"
  cases = [
    cli.TestCase(name="flux.testcondition", status="passed", message="ok"),
    cli.TestCase(name="pod.sample-api-test", status="failed", message="phase=Failed", details="boom"),
  ]

  cli._write_junit(junit_file, "helmrelease.sample-api", cases)

  xml = junit_file.read_text(encoding="utf-8")
  assert "tests=\"2\"" in xml
  assert "failures=\"1\"" in xml
  assert "pod.sample-api-test" in xml


def test_click_short_options_are_wired() -> None:
  runner = CliRunner()

  with patch("helmrelease_verifier.cli.run", return_value=0) as run_mock:
    result = runner.invoke(
      cli.main,
      ["verify", "-n", "team-stage", "-r", "sample-api", "-e", "1.2.3", "-o", "TEST.xml"],
    )

  assert result.exit_code == 0
  run_mock.assert_called_once_with(
    namespace="team-stage",
    release="sample-api",
    expected_version="1.2.3",
    timeout_minutes=15,
    wait_timeout_seconds=None,
    check_interval_seconds=15,
    log_tail=200,
    junit_file="TEST.xml",
  )


def test_click_pytest_mode_discovery_is_wired() -> None:
  runner = CliRunner()

  with (
    patch(
      "helmrelease_verifier.cli.discover_targets",
      return_value=[{"backend": "flux", "namespace": "team-stage", "name": "sample-api"}],
    ) as discover_mock,
    patch("helmrelease_verifier.cli._run_pytest_dynamic", return_value=0) as pytest_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-A", "-r", "sample", "-w", "0", "-P", "2", "-o", "out.html"],
    )

  assert result.exit_code == 0
  discover_mock.assert_called_once_with(
    namespace_filters=(),
    all_namespaces=True,
    release_filter="sample",
    controller_filters=("flux",),
  )
  pytest_mock.assert_called_once()
  call_kwargs = pytest_mock.call_args.kwargs
  assert call_kwargs["sweep_wait_seconds"] == 0
  assert call_kwargs["parallel"] == 2
  assert call_kwargs["html_report"] == "out.html"


def test_click_pytest_mode_supports_multiple_controllers() -> None:
  runner = CliRunner()

  with (
    patch(
      "helmrelease_verifier.cli.discover_targets",
      return_value=[
        {"backend": "flux", "namespace": "team-stage", "name": "sample-api"},
        {"backend": "argo", "namespace": "team-stage", "name": "sample-app"},
      ],
    ) as discover_mock,
    patch("helmrelease_verifier.cli._run_pytest_dynamic", return_value=0) as pytest_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-A", "-c", "flux", "-c", "argo", "-r", "sample", "-o", "out.html"],
    )

  assert result.exit_code == 0
  discover_mock.assert_called_once_with(
    namespace_filters=(),
    all_namespaces=True,
    release_filter="sample",
    controller_filters=("flux", "argo"),
  )
  run_targets = pytest_mock.call_args.kwargs["targets"]
  assert len(run_targets) == 2


def test_click_pytest_mode_regex_filter_uses_discovery() -> None:
  runner = CliRunner()

  with (
    patch(
      "helmrelease_verifier.cli.discover_targets",
      return_value=[{"backend": "flux", "namespace": "team-stage", "name": "sample-api"}],
    ) as discover_mock,
    patch("helmrelease_verifier.cli._run_pytest_dynamic", return_value=0) as pytest_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-n", "team-stage", "-r", ".+", "-o", "out.html"],
    )

  assert result.exit_code == 0
  discover_mock.assert_called_once_with(
    namespace_filters=("team-stage",),
    all_namespaces=False,
    release_filter=".+",
    controller_filters=("flux",),
  )
  pytest_mock.assert_called_once()


def test_click_single_mode_uses_current_namespace_by_default() -> None:
  runner = CliRunner()

  with (
    patch("helmrelease_verifier.cli._current_kube_namespace", return_value="team-stage") as ns_mock,
    patch("helmrelease_verifier.cli.run", return_value=0) as run_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-r", "sample-api", "-e", "1.2.3", "-o", "TEST.xml"],
    )

  assert result.exit_code == 0
  ns_mock.assert_called_once()
  run_mock.assert_called_once_with(
    namespace="team-stage",
    release="sample-api",
    expected_version="1.2.3",
    timeout_minutes=15,
    wait_timeout_seconds=None,
    check_interval_seconds=15,
    log_tail=200,
    junit_file="TEST.xml",
  )


def test_click_discovery_mode_uses_current_namespace_by_default() -> None:
  runner = CliRunner()

  with (
    patch("helmrelease_verifier.cli._current_kube_namespace", return_value="team-stage") as ns_mock,
    patch(
      "helmrelease_verifier.cli.discover_targets",
      return_value=[{"backend": "flux", "namespace": "team-stage", "name": "sample-api"}],
    ) as discover_mock,
    patch("helmrelease_verifier.cli._run_pytest_dynamic", return_value=0) as pytest_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-r", ".+", "-o", "out.html"],
    )

  assert result.exit_code == 0
  ns_mock.assert_called_once()
  discover_mock.assert_called_once_with(
    namespace_filters=("team-stage",),
    all_namespaces=False,
    release_filter=".+",
    controller_filters=("flux",),
  )
  pytest_mock.assert_called_once()


def test_click_discovery_mode_without_release_matches_all() -> None:
  runner = CliRunner()

  with (
    patch(
      "helmrelease_verifier.cli.discover_targets",
      return_value=[{"backend": "flux", "namespace": "team-stage", "name": "sample-api"}],
    ) as discover_mock,
    patch("helmrelease_verifier.cli._run_pytest_dynamic", return_value=0) as pytest_mock,
  ):
    result = runner.invoke(
      cli.main,
      ["verify", "-n", "team-stage", "-o", "out.html"],
    )

  assert result.exit_code == 0
  discover_mock.assert_called_once_with(
    namespace_filters=("team-stage",),
    all_namespaces=False,
    release_filter="",
    controller_filters=("flux",),
  )
  pytest_mock.assert_called_once()


def test_verify_target_for_plan_argo_stub() -> None:
  outcome = cli.verify_target_for_plan(
    {
      "backend": "argo",
      "namespace": "team-stage",
      "name": "sample-app",
      "timeout_minutes": 15,
      "wait_timeout_seconds": 0,
      "check_interval_seconds": 15,
      "log_tail": 200,
    }
  )

  assert outcome.exit_code == 0
  assert outcome.summary == "argo stub"
  assert outcome.test_cases[0].name == "argo.stub"


def test_pytest_plugin_keeps_backend_prefix_in_nodeid() -> None:
  class _CallSpec:
    id = "argo::team-stage/sample-app"

  class _Item:
    callspec = _CallSpec()
    _nodeid = ""

  item = _Item()
  pytest_plugin.pytest_collection_modifyitems([item])

  assert item._nodeid == "argo::team-stage/sample-app"
