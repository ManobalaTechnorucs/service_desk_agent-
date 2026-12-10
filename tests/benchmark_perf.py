"""Performance benchmark measuring P50/P95/P99 latency, concurrency, and cache hit rate."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api_clients.stackexchange_client import StackExchangeClient
from observability.metrics import MetricsCollector, _percentile
from tests.test_conversation import _build_test_agent


async def run_benchmark() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        agent = _build_test_agent(Path(tmp))
        queries = [
            "My laptop is running slowly",
            "Outlook is not opening",
            "Hello",
            "SAP ERP error 503",
            "Confirm & Send",
        ]

        # 1. Sequential latency benchmark (25 turns)
        latencies: list[float] = []
        for i in range(25):
            q = queries[i % len(queries)]
            t0 = time.perf_counter()
            await agent.handle_message(user_id=f"bench_u_{i % 5}", conversation_id=f"bench_c_{i % 5}", message=q)
            latencies.append((time.perf_counter() - t0) * 1000)

        latencies.sort()
        print(
            f"Sequential (25 turns): P50={_percentile(latencies, 50)}ms | "
            f"P95={_percentile(latencies, 95)}ms | P99={_percentile(latencies, 99)}ms"
        )

        # 2. Concurrent burst (15 simultaneous users)
        t_conc = time.perf_counter()
        await asyncio.gather(
            *(
                agent.handle_message(
                    user_id=f"conc_u_{i}",
                    conversation_id=f"conc_c_{i}",
                    message="My laptop is slow",
                )
                for i in range(15)
            )
        )
        conc_ms = round((time.perf_counter() - t_conc) * 1000, 2)
        print(f"Concurrent burst (15 simultaneous users): total={conc_ms}ms | avg={round(conc_ms / 15, 2)}ms/req")

        # 3. Cache effectiveness benchmark
        se = StackExchangeClient(cache_ttl_seconds=60)
        search_resp = MagicMock()
        search_resp.raise_for_status.return_value = None
        search_resp.json.return_value = {
            "items": [{"question_id": 1, "title": "DNS", "link": "https://superuser.com/q/1", "tags": ["dns"], "body": "<p>DNS</p>"}]
        }
        ans_resp = MagicMock()
        ans_resp.raise_for_status.return_value = None
        ans_resp.json.return_value = {
            "items": [{"answer_id": 2, "question_id": 1, "is_accepted": True, "score": 5, "body": "<p>1. Flush DNS</p>"}]
        }
        mock_http = MagicMock()
        mock_http.__enter__.return_value = mock_http
        mock_http.__exit__.return_value = None
        mock_http.get.side_effect = [search_resp, ans_resp]
        with patch("api_clients.stackexchange_client.httpx.Client", return_value=mock_http):
            t_miss = time.perf_counter()
            se.search_solutions("flush dns")
            miss_ms = round((time.perf_counter() - t_miss) * 1000, 3)

            t_hit = time.perf_counter()
            for _ in range(10):
                se.search_solutions("flush dns")
            hit_ms = round(((time.perf_counter() - t_hit) / 10) * 1000, 3)
        print(f"SuperUser Cache: miss={miss_ms}ms | hit_avg={hit_ms}ms | external_calls={mock_http.get.call_count} (for 11 queries)")


if __name__ == "__main__":
    asyncio.run(run_benchmark())
