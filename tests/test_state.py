"""Shared-state initializer tests."""
from orchestration.state import initial_state


def test_initial_state_has_safe_independent_defaults():
    first = initial_state("one", "Topic")
    second = initial_state("two", "Other")
    first["errors"].append("problem")
    assert first["research_id"] == "one"
    assert second["errors"] == []
    assert second["revision_count"] == 0
