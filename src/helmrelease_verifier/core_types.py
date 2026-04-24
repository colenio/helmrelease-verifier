from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TestCase:
  name: str
  status: str
  message: str = ""
  details: str = ""


@dataclass
class VerifyOutcome:
  exit_code: int
  summary: str
  test_cases: list[TestCase]


class VerifierError(RuntimeError):
  pass
