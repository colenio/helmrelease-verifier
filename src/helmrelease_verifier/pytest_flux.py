from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from helmrelease_verifier.cli import verify_target_for_plan

_PLAN_ENV = "HELMRELEASE_VERIFIER_PLAN_PATH"


def _load_plan() -> list[dict[str, Any]]:
  plan_path = os.environ.get(_PLAN_ENV, "")
  if not plan_path:
    raise RuntimeError(f"Missing environment variable {_PLAN_ENV} for dynamic HelmRelease pytest run")

  payload = json.loads(Path(plan_path).read_text(encoding="utf-8"))
  if not isinstance(payload, list):
    raise RuntimeError("Dynamic HelmRelease plan must be a JSON list")
  return payload


PLAN = _load_plan()


@pytest.mark.parametrize("target", PLAN, ids=lambda it: f"{it['backend']}::{it['namespace']}/{it['name']}")
def test_controller_target(target: dict[str, Any]) -> None:
  outcome = verify_target_for_plan(target)
  assert outcome.exit_code == 0, outcome.summary
