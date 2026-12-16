"""Explicit expectations around an ordinary test's operation and oracle."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pyarrow as pa
import pytest
from packaging.version import Version

# The environment point the Decimal round refusal (item 441) is applicable at: pyarrow>=26.0.0, open-ended.
# Below it the gate is not selected and the earlier expectations hold.
ARROW_GATE_ACTIVE = Version(pa.__version__) >= Version("26.0.0")


@contextmanager
def expect_call_failure(
    *,
    reason: str,
    errors: tuple[type[BaseException], ...],
    when: bool = True,
) -> Iterator[None]:
    """Execute the selected call; only its exact known failure may xfail.

    Fixture setup and teardown remain outside this boundary. A corrected result
    fails strictly, while unrelated exceptions (including subtypes) propagate.
    """
    if not when:
        yield
        return
    try:
        yield
    except BaseException as error:
        if type(error) not in errors:
            raise
        pytest.xfail(reason)
    else:
        pytest.fail(f"[XPASS(strict)] {reason}", pytrace=False)
