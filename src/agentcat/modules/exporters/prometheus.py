"""Opt-in Prometheus metrics for one AgentCat exporter."""

import math
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import import_module
from threading import Lock, Thread

from ...types import Event, EventType, PrometheusExporterConfig
from ..logging import write_to_log
from . import Exporter


class PrometheusExporter(Exporter):
    """Serve an isolated metrics registry on loopback until destroy() is called."""

    def __init__(self, config: PrometheusExporterConfig) -> None:
        try:
            client = import_module("prometheus_client")
        except ImportError as exc:
            raise ImportError("Install agentcat[prometheus] to enable metrics") from exc

        port = config.get("port", 9090)
        path = config.get("path", "/metrics")
        prefix = config.get("prefix", "agentcat_")
        self._limit = config.get("max_tools", 100)
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Invalid Prometheus port")
        if not re.fullmatch(r"/[A-Za-z0-9_./-]*", path):
            raise ValueError("Invalid Prometheus path")
        if prefix and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", prefix):
            raise ValueError("Invalid Prometheus prefix")
        if type(self._limit) is not int or self._limit < 0:
            raise ValueError("Invalid Prometheus max_tools")

        self._tools: set[str] = set()
        self._lock = Lock()
        registry = client.CollectorRegistry()
        labels = ("event_type", "tool_name", "is_error")
        self._events = client.Counter(
            prefix + "events_total", "AgentCat events.", labels, registry=registry
        )
        self._duration = client.Histogram(
            prefix + "event_duration_seconds",
            "AgentCat event duration in seconds.",
            labels,
            registry=registry,
        )

        class Handler(BaseHTTPRequestHandler):
            timeout = 2

            def do_GET(self) -> None:
                if self.path != path:
                    self.send_error(404)
                    return
                data = client.generate_latest(registry)
                self.send_response(200)
                self.send_header("Content-Type", client.CONTENT_TYPE_LATEST)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:
                # Never write access logs to an MCP server's streams.
                pass

        self._server = HTTPServer(("127.0.0.1", port), Handler)
        self.port = self._server.server_port
        self._thread = Thread(
            target=self._server.serve_forever, args=(0.1,), daemon=True
        )
        try:
            self._thread.start()
        except Exception:
            self._server.server_close()
            raise

    def _tool_label(self, event: Event) -> str:
        name = event.resource_name
        if event.event_type != EventType.MCP_TOOLS_CALL or not name:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name):
            return "__other__"
        with self._lock:
            if name not in self._tools and len(self._tools) >= self._limit:
                return "__other__"
            self._tools.add(name)
        return str(name)

    def export(self, event: Event) -> None:
        try:
            labels = (
                event.event_type or "unknown",
                self._tool_label(event),
                "true" if event.is_error else "false",
            )
            self._events.labels(*labels).inc()
            ms = event.duration
            if ms is not None and ms >= 0 and math.isfinite(ms):
                self._duration.labels(*labels).observe(ms / 1000)
        except Exception:
            write_to_log("Failed to record a Prometheus event")

    def destroy(self) -> None:
        """Stop serving and release the listener, including on repeated calls."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
