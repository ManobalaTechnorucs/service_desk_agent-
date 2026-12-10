"""Structured logging configuration and in-process latency/usage metrics collector."""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

import structlog


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog with contextvars (correlation_id, session_id) and level filtering."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", level=level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.dev.ConsoleRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=True,
    )


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 2)


class MetricsCollector:
    """Thread-safe application metrics collector for latency percentiles, LLM usage, and reliability."""

    def __init__(self, max_samples: int = 1000) -> None:
        self._lock = threading.Lock()
        self._latencies_ms: deque[float] = deque(maxlen=max_samples)
        self.total_requests: int = 0
        self.failed_requests: int = 0
        self.llm_calls: int = 0
        self.llm_prompt_tokens: int = 0
        self.llm_completion_tokens: int = 0
        self.external_api_calls: int = 0
        self.external_api_failures: int = 0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.tickets_created: int = 0
        self.tickets_failed: int = 0
        self.ticket_duplicates_prevented: int = 0

    def record_request(self, latency_ms: float, *, success: bool = True) -> None:
        with self._lock:
            self.total_requests += 1
            if not success:
                self.failed_requests += 1
            self._latencies_ms.append(latency_ms)

    def record_llm_usage(self, prompt_tokens: int, completion_tokens: int) -> None:
        with self._lock:
            self.llm_calls += 1
            self.llm_prompt_tokens += prompt_tokens
            self.llm_completion_tokens += completion_tokens

    def record_external_api(self, *, success: bool = True) -> None:
        with self._lock:
            self.external_api_calls += 1
            if not success:
                self.external_api_failures += 1

    def record_cache(self, *, hit: bool) -> None:
        with self._lock:
            if hit:
                self.cache_hits += 1
            else:
                self.cache_misses += 1

    def record_ticket_outcome(self, *, success: bool, duplicate: bool = False) -> None:
        with self._lock:
            if duplicate:
                self.ticket_duplicates_prevented += 1
            elif success:
                self.tickets_created += 1
            else:
                self.tickets_failed += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            sorted_lat = sorted(self._latencies_ms)
            total_cache = self.cache_hits + self.cache_misses
            return {
                "requests": {
                    "total": self.total_requests,
                    "failed": self.failed_requests,
                    "p50_ms": _percentile(sorted_lat, 50),
                    "p95_ms": _percentile(sorted_lat, 95),
                    "p99_ms": _percentile(sorted_lat, 99),
                },
                "llm": {
                    "calls": self.llm_calls,
                    "prompt_tokens": self.llm_prompt_tokens,
                    "completion_tokens": self.llm_completion_tokens,
                    "total_tokens": self.llm_prompt_tokens + self.llm_completion_tokens,
                },
                "external_apis": {
                    "calls": self.external_api_calls,
                    "failures": self.external_api_failures,
                },
                "cache": {
                    "hits": self.cache_hits,
                    "misses": self.cache_misses,
                    "hit_rate": round(self.cache_hits / total_cache, 4) if total_cache else 0.0,
                },
                "tickets": {
                    "created": self.tickets_created,
                    "failed": self.tickets_failed,
                    "duplicates_prevented": self.ticket_duplicates_prevented,
                },
            }


metrics_collector = MetricsCollector()
