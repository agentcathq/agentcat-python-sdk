"""Scrape an actual loopback listener without depending on a Prometheus daemon."""

import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection

import pytest
from prometheus_client.parser import text_string_to_metric_families

from agentcat.modules.telemetry import TelemetryManager
from agentcat.types import Event


def scrape(port, path="/metrics"):
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request("GET", path)
        response = client.getresponse()
        return (
            response.status,
            response.getheader("Content-Type"),
            response.read().decode(),
        )
    finally:
        client.close()


def samples(text, name):
    return [
        s
        for f in text_string_to_metric_families(text)
        for s in f.samples
        if s.name == name
    ]


def tool(name, **kwargs):
    return Event(event_type="mcp:tools/call", resource_name=name, **kwargs)


def test_manager_scrape_and_shutdown():
    manager = TelemetryManager(
        {
            "local": {
                "type": "prometheus",
                "port": 0,
                "path": "/stats",
                "prefix": "demo_",
            }
        }
    )
    try:
        exporter = manager.exporters["local"]
        port = exporter.port
        manager.export(
            tool("lookup", duration=250, is_error=True, session_id="private")
        )
        assert scrape(port)[0] == 404
        status, content_type, text = scrape(port, "/stats")
        assert status == 200 and content_type.startswith("text/plain")
        assert "private" not in text and "process_" not in text
        (counter,) = samples(text, "demo_events_total")
        assert counter.labels == {
            "event_type": "mcp:tools/call",
            "tool_name": "lookup",
            "is_error": "true",
        }
        assert counter.value == 1
        assert samples(text, "demo_event_duration_seconds_sum")[0].value == 0.25
        assert samples(text, "demo_event_duration_seconds_count")[0].value == 1
        assert samples(text, "demo_event_duration_seconds_bucket")
    finally:
        manager.destroy()
        manager.destroy()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1)


def test_bounded_labels_concurrent_calls_and_missing_duration():
    manager = TelemetryManager(
        {"local": {"type": "prometheus", "port": 0, "max_tools": 2}}
    )
    try:
        port = manager.exporters["local"].port
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(manager.export, [tool(f"tool_{i}") for i in range(32)]))
        manager.export(Event(event_type="agentcat:custom", resource_name="private"))
        manager.export(tool("private/path", duration=0))
        text = scrape(port)[2]
        events = samples(text, "agentcat_events_total")
        assert sum(s.value for s in events) == 34
        assert len(events) == 4
        assert "private" not in text
        assert samples(text, "agentcat_event_duration_seconds_count")[0].value == 1
    finally:
        manager.destroy()


def test_multiple_registries_and_busy_port():
    manager = TelemetryManager(
        {"a": {"type": "prometheus", "port": 0}, "b": {"type": "prometheus", "port": 0}}
    )
    try:
        a, b = manager.exporters.values()
        other = TelemetryManager({"other": {"type": "prometheus", "port": a.port}})
        assert other.get_exporter_count() == 0
        a.export(tool("one"))
        assert samples(scrape(a.port)[2], "agentcat_events_total")
        assert not samples(scrape(b.port)[2], "agentcat_events_total")
    finally:
        manager.destroy()


@pytest.mark.parametrize(
    "bad",
    [
        {"path": "metrics"},
        {"path": "/x?y"},
        {"prefix": "bad-name"},
        {"max_tools": -1},
        {"port": 65536},
    ],
)
def test_bad_config_does_not_stop_tracking(bad):
    manager = TelemetryManager({"bad": {"type": "prometheus", "port": 0, **bad}})
    try:
        assert manager.get_exporter_count() == 0
    finally:
        manager.destroy()


def test_missing_extra_is_nonfatal(monkeypatch):
    monkeypatch.setitem(sys.modules, "prometheus_client", None)
    manager = TelemetryManager({"local": {"type": "prometheus", "port": 0}})
    try:
        assert manager.get_exporter_count() == 0
    finally:
        manager.destroy()


def test_queue_reuses_listener_and_releases_port_on_reconfiguration(monkeypatch):
    from agentcat.modules import event_queue
    from agentcat.types import UnredactedEvent

    monkeypatch.setattr(event_queue, "_telemetry_manager", None)
    config = {"metrics": {"type": "prometheus", "port": 0}}
    try:
        event_queue.configure_telemetry(config)
        manager = event_queue._telemetry_manager
        port = manager.exporters["metrics"].port
        event_queue.EventQueue()._process_event(
            UnredactedEvent(event_type="mcp:tools/call", resource_name="lookup")
        )
        event_queue.configure_telemetry(config)
        assert manager is event_queue._telemetry_manager
        assert samples(scrape(port)[2], "agentcat_events_total")[0].value == 1
        config["metrics"].update(port=port, path="/new")
        event_queue.configure_telemetry(config)
        assert scrape(port)[0] == 404
        assert scrape(port, "/new")[0] == 200
    finally:
        event_queue.set_telemetry_manager(None)
