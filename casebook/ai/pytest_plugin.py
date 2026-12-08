"""Record collection and expected-failure state for a registered pytest run."""

import json
import os
from pathlib import Path


class CollectionRecorder:
    """Record bounded test IDs and xfail markers alongside the independent JUnit report."""

    def __init__(self, destination):
        self.destination = destination
        self.nodes = []
        self.total = 0
        self.expected_failures = set()

    def pytest_collection_finish(self, session):
        """Keep the true collection count even when the retained node list is capped."""
        self.total = len(session.items)
        self.nodes = [item.nodeid[:512] for item in session.items[:4000]]
        self.expected_failures = {item.nodeid[:512] for item in session.items[:4000]
                                  if item.get_closest_marker("xfail") is not None}

    def pytest_runtest_logreport(self, report):
        """Retain dynamically reported xfail states as well as collection-time markers."""
        if getattr(report, "wasxfail", None) and len(self.expected_failures) < 4000:
            self.expected_failures.add(report.nodeid[:512])

    def pytest_sessionfinish(self, session, exitstatus):
        """Persist collection evidence used to reject empty or incomplete runner success."""
        self.destination.write_text(json.dumps({
            "collected_total": self.total, "node_ids": self.nodes,
            "expected_failures": sorted(self.expected_failures),
        }), encoding="utf-8")


def pytest_configure(config):
    """Register collection recording only when Casebook supplies an output destination."""
    destination = os.environ.get("CASEBOOK_PYTEST_COLLECTION")
    if destination:
        config.pluginmanager.register(CollectionRecorder(
            Path(destination)), "casebook-collection")
