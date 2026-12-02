"""Task 4.4: harness.execute holds what main() did; main only writes the file."""

import inspect

import evalpath  # noqa: F401
import pytest


@pytest.mark.case("HARNESS-EXECUTE-RETURNS-RESULT")
def test_execute_takes_args_and_an_optional_transport() -> None:
    import harness  # type: ignore[import-not-found]

    sig = inspect.signature(harness.execute)
    assert list(sig.parameters) == ["args", "transport"]
    assert sig.parameters["transport"].default is None
