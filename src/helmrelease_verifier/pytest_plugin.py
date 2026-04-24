from __future__ import annotations

from typing import Any


def pytest_collection_modifyitems(items: list[Any]) -> None:
  for item in items:
    if hasattr(item, "callspec") and item.callspec is not None:
      node_id = str(item.callspec.id)
      if "::" not in node_id:
        node_id = f"target::{node_id}"
      item._nodeid = node_id
