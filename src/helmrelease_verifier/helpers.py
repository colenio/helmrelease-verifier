from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import click

from helmrelease_verifier.core_types import TestCase


def _looks_like_regex(value: str) -> bool:
  return bool(re.search(r"[.\^$*+?{}\[\]\\|()]", value))


def _matches_filter(value: str, filter_value: str) -> bool:
  if not filter_value:
    return True
  if _looks_like_regex(filter_value):
    return bool(re.search(filter_value, value))
  return value == filter_value


def _resolve_outputs_for_pytest(outputs: tuple[str, ...]) -> tuple[str, str]:
  html_report = ""
  junit_report = ""

  for output in outputs:
    suffix = Path(output).suffix.lower()
    if suffix in {".html", ".htm"}:
      if html_report:
        raise click.ClickException("Multiple HTML outputs provided. Use only one .html output file.")
      html_report = output
      continue
    if suffix == ".xml":
      if junit_report:
        raise click.ClickException("Multiple XML outputs provided. Use only one .xml output file.")
      junit_report = output
      continue
    raise click.ClickException(f"Unsupported output format for '{output}'. Use .html or .xml")

  if not html_report and not junit_report:
    html_report = "pytest-report.html"

  return html_report, junit_report


def _resolve_output_for_single(outputs: tuple[str, ...]) -> str:
  junit_file = ""
  for output in outputs:
    suffix = Path(output).suffix.lower()
    if suffix != ".xml":
      raise click.ClickException(
        f"Single mode supports only .xml output files, got '{output}'."
      )
    if junit_file:
      raise click.ClickException("Single mode supports only one output file.")
    junit_file = output
  return junit_file


def _find_condition(resource: dict[str, Any], condition_type: str) -> dict[str, Any] | None:
  conditions = resource.get("status", {}).get("conditions", [])
  for condition in conditions:
    if condition.get("type") == condition_type:
      return condition
  return None


def _chart_version(helmrelease: dict[str, Any]) -> str:
  history = helmrelease.get("status", {}).get("history", [])
  if not history:
    return ""
  return str(history[0].get("chartVersion", ""))


def _is_suspended(helmrelease: dict[str, Any]) -> bool:
  return bool(helmrelease.get("spec", {}).get("suspend", False))


def _write_junit(path: Path, suite_name: str, test_cases: list[TestCase]) -> None:
  failures = sum(1 for case in test_cases if case.status == "failed")
  testsuite = ET.Element(
    "testsuite",
    {
      "name": suite_name,
      "tests": str(len(test_cases)),
      "failures": str(failures),
      "errors": "0",
      "skipped": "0",
    },
  )

  for case in test_cases:
    testcase = ET.SubElement(testsuite, "testcase", {"name": case.name, "classname": suite_name})
    if case.status == "failed":
      failure = ET.SubElement(testcase, "failure", {"message": case.message or "failed"})
      failure.text = case.details or case.message or "no details"
    else:
      system_out = ET.SubElement(testcase, "system-out")
      system_out.text = case.details or case.message

  testsuites = ET.Element("testsuites")
  testsuites.append(testsuite)
  path.parent.mkdir(parents=True, exist_ok=True)
  ET.ElementTree(testsuites).write(path, encoding="utf-8", xml_declaration=True)
