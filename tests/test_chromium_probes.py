"""The Chromium observations the geometry tests rely on still reproduce (skipped when headless Chromium is not available)."""
from __future__ import annotations

import pytest

from features.chromium_probes import PROBES, close, render_probes


def test_recorded_chromium_observations_reproduce() -> None:
    try:
        found = render_probes(PROBES)
    except Exception as error:  # noqa: BLE001 - no browser on this machine
        pytest.skip(f"headless Chromium unavailable: {error!r}")
    wrong = [(p[0], found[p[0]], p[4]) for p in PROBES if not close(found[p[0]], p[4])]
    assert wrong == []
