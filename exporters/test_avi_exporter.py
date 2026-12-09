#!/usr/bin/env python3
"""Unit tests for the strictly read-only Avi Prometheus exporter."""

from __future__ import annotations

import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
import unittest
from unittest import mock

import avi_exporter


class FakeAviClient:
    def __init__(self, fail: bool = False) -> None:
        self.tenant = "admin"
        self.fail = fail
        self.calls: list[tuple[str, str | None]] = []

    def fetch_metrics(self, entity: str, tenant: str | None = None) -> str:
        self.calls.append((entity, tenant))
        if self.fail:
            raise RuntimeError("controller unreachable")
        return f'# ok {entity}\navi_test_metric{{type="{entity}",tenant="{tenant}"}} 1.0\n'


class AviExporterTest(unittest.TestCase):
    def _start_server(self, client: FakeAviClient, cache_ttl: float = 10.0):
        server = ThreadingHTTPServer(("127.0.0.1", 0), avi_exporter.make_handler(client, cache_ttl=cache_ttl))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return server.server_address[1]

    def _req(self, port: int, method: str, path: str) -> tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8")
        finally:
            conn.close()

    def test_unwrap_prometheus_text(self) -> None:
        raw = b'"# Successfully gathered 1 metrics\\navi_controller_stats_avg_cpu_usage{type=\\"controller\\"} 1.5\\n"'
        unwrapped = avi_exporter.unwrap_prometheus_text(raw)
        self.assertEqual(
            unwrapped,
            '# Successfully gathered 1 metrics\navi_controller_stats_avg_cpu_usage{type="controller"} 1.5\n',
        )

    def test_format_se_interface_metrics_multi_nic(self) -> None:
        payload = {
            "results": [
                {
                    "entity_uuid": "se-1",
                    "series": [
                        {"header": {"name": "se_if.avg_rx_pkts", "obj_id": "eth1", "tenant_uuid": "admin"}, "data": [{"value": 100.0}]},
                        {"header": {"name": "se_if.avg_tx_pkts", "obj_id": "eth1", "tenant_uuid": "admin"}, "data": [{"value": 50.0}]},
                        {"header": {"name": "se_if.avg_rx_pkts", "obj_id": "eth2", "tenant_uuid": "admin"}, "data": [{"value": 25.5}]},
                        {"header": {"name": "se_if.avg_tx_pkts", "obj_id": "eth2", "tenant_uuid": "admin"}, "data": [{"value": 14.5}]},
                        {"header": {"name": "se_if.avg_bandwidth", "obj_id": "eth1", "tenant_uuid": "admin"}, "data": [{"value": 40000.0}]},
                    ],
                }
            ]
        }
        text = avi_exporter.format_se_interface_metrics(payload, {"se-1": "avi-se-01"})
        self.assertIn('avi_se_interface_rx_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01", interface="eth1"} 100.000000', text)
        self.assertIn('avi_se_interface_tx_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01", interface="eth1"} 50.000000', text)
        self.assertIn('avi_se_interface_total_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01", interface="eth1"} 150.000000', text)
        self.assertIn('avi_se_interface_total_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01", interface="eth2"} 40.000000', text)
        self.assertIn('avi_se_total_rx_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01"} 125.500000', text)
        self.assertIn('avi_se_total_tx_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01"} 64.500000', text)
        self.assertIn('avi_se_total_pps{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01"} 190.000000', text)

    def test_allowlisted_entities_and_caching(self) -> None:
        client = FakeAviClient()
        port = self._start_server(client, cache_ttl=60.0)

        status, body = self._req(port, "GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body, "ok\n")

        for entity in ("controller", "serviceengine", "serviceengine_interfaces", "inventory", "virtualservice", "pool"):
            status, body = self._req(port, "GET", f"/metrics/{entity}?tenant=admin")
            self.assertEqual(status, 200)
            self.assertIn(f'type="{entity}"', body)

        status, _ = self._req(port, "GET", "/metrics/controller?tenant=admin")
        self.assertEqual(status, 200)
        self.assertEqual(len(client.calls), 6)

    def test_format_inventory_metrics(self) -> None:
        text = avi_exporter.format_inventory_metrics(
            cluster_runtime={"node_states": [{"name": "198.51.100.10", "state": "CLUSTER_ACTIVE", "role": "CLUSTER_LEADER"}]},
            cluster_version={"Version": "32.1.4"},
            license_ledger={"tier_usages": [{"tier": "ENTERPRISE", "usage": {"available": 8.0, "consumed": 6.0}}]},
            vs_inventory={
                "results": [
                    {
                        "config": {"uuid": "vs-1", "name": "vs-app-443"},
                        "runtime": {
                            "oper_status": {"state": "OPER_UP"},
                            "percent_ses_up": 100,
                            "vip_summary": [{"service_engine": [{"uuid": "se-1", "primary": True, "active_on_se": True}]}],
                        },
                    }
                ]
            },
            se_inventory={
                "results": [
                    {
                        "config": {"uuid": "se-1", "name": "avi-se-01", "se_group_ref": "https://c/api/serviceenginegroup/seg-1"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "hb_status": {"num_hb_misses": 0}},
                    }
                ]
            },
            se_groups={"results": [{"uuid": "seg-1", "max_vs_per_se": 10}]},
            pool_inventory={
                "results": [
                    {
                        "config": {"uuid": "pool-1", "name": "pool-app-443"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "num_servers": 2, "num_servers_enabled": 2, "num_servers_up": 2},
                    }
                ]
            },
            alerts_payload={"results": [{"level": "ALERT_MEDIUM"}]},
        )
        self.assertIn('avi_controller_version_info{type="controller", version="32.1.4"} 1', text)
        self.assertIn('avi_license_cores_used_percent{type="controller", tier="ENTERPRISE"} 75.0000', text)
        self.assertIn('avi_vs_oper_status{uuid="vs-1", type="virtualservice", tenant="admin", name="vs-app-443", state="OPER_UP"} 1', text)
        self.assertIn('avi_vs_hosted_on_se{uuid="vs-1", type="virtualservice", tenant="admin", name="vs-app-443", se_name="avi-se-01", primary="true"} 1', text)
        self.assertIn('avi_se_vs_count{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01"} 1', text)
        self.assertIn('avi_se_vs_capacity_used_percent{uuid="se-1", type="serviceengine", tenant="admin", name="avi-se-01"} 10.00', text)
        self.assertIn('avi_pool_servers_up{uuid="pool-1", type="pool", tenant="admin", name="pool-app-443"} 2', text)
        self.assertIn('avi_controller_alerts_scrape_success{type="controller", tenant="admin"} 1', text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_MEDIUM"} 1', text)

    def test_alert_feed_failure_omits_counts_and_marks_scrape_failed(self) -> None:
        client = avi_exporter.AviMetricsClient(
            controller="avi-ctrl.example.test",
            username="prometheus-ro",
            password="synthetic-password",
        )
        responses: dict[str, dict | Exception] = {
            "/api/cluster/runtime": {"node_states": [{"name": "node-1", "state": "CLUSTER_ACTIVE", "role": "CLUSTER_LEADER"}]},
            "/api/cluster/version": {"Version": "32.1.4"},
            "/api/licensing/ledger/details": {"tier_usages": []},
            "/api/virtualservice-inventory?page_size=200": {"count": 0, "results": []},
            "/api/serviceengine-inventory?page_size=200": {"count": 0, "results": []},
            "/api/serviceenginegroup?fields=max_vs_per_se&page_size=200": {"count": 0, "results": []},
            "/api/pool-inventory?page_size=200": {"count": 0, "results": []},
            "/api/alert?page_size=100": TimeoutError("alert endpoint timed out"),
        }

        def fake_get_json(path: str, tenant: str) -> dict:
            val = responses[path]
            if isinstance(val, Exception):
                raise val
            return val

        with mock.patch.object(client, "_get_json", side_effect=fake_get_json):
            failed_text = client.fetch_inventory_metrics(tenant="admin")

        self.assertIn('avi_controller_alerts_scrape_success{type="controller", tenant="admin"} 0', failed_text)
        self.assertNotIn("avi_controller_alerts_count", failed_text)

        responses["/api/alert?page_size=100"] = {"count": 0, "results": []}
        with mock.patch.object(client, "_get_json", side_effect=fake_get_json):
            empty_ok_text = client.fetch_inventory_metrics(tenant="admin")

        self.assertIn('avi_controller_alerts_scrape_success{type="controller", tenant="admin"} 1', empty_ok_text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_HIGH"} 0', empty_ok_text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_MEDIUM"} 0', empty_ok_text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_LOW"} 0', empty_ok_text)

    def test_inventory_and_se_interface_follow_two_page_responses(self) -> None:
        client = avi_exporter.AviMetricsClient(
            controller="avi-ctrl.example.test",
            username="prometheus-ro",
            password="synthetic-password",
        )
        json_pages: dict[str, dict] = {
            "/api/cluster/runtime": {"node_states": [{"name": "node-1", "state": "CLUSTER_ACTIVE", "role": "CLUSTER_LEADER"}]},
            "/api/cluster/version": {"Version": "32.1.4"},
            "/api/licensing/ledger/details": {"tier_usages": []},
            "/api/virtualservice-inventory?page_size=200": {
                "count": 2,
                "next": "https://avi-ctrl.example.test:443/api/virtualservice-inventory?page=2&page_size=200",
                "results": [
                    {
                        "config": {"uuid": "vs-1", "name": "vs-one"},
                        "runtime": {
                            "oper_status": {"state": "OPER_UP"},
                            "percent_ses_up": 100,
                            "vip_summary": [{"service_engine": [{"uuid": "se-2", "primary": True, "active_on_se": True}]}],
                        },
                    }
                ],
            },
            "/api/virtualservice-inventory?page=2&page_size=200": {
                "count": 2,
                "results": [
                    {
                        "config": {"uuid": "vs-2", "name": "vs-two"},
                        "runtime": {"oper_status": {"state": "OPER_DOWN"}, "percent_ses_up": 0, "vip_summary": []},
                    }
                ],
            },
            "/api/serviceengine-inventory?page_size=200": {
                "count": 2,
                "next": "/api/serviceengine-inventory?page=2&page_size=200",
                "results": [
                    {
                        "config": {"uuid": "se-1", "name": "avi-se-01", "se_group_ref": "https://avi-ctrl.example.test/api/serviceenginegroup/seg-2"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "hb_status": {"num_hb_misses": 0}},
                    }
                ],
            },
            "/api/serviceengine-inventory?page=2&page_size=200": {
                "count": 2,
                "results": [
                    {
                        "config": {"uuid": "se-2", "name": "avi-se-02", "se_group_ref": "https://avi-ctrl.example.test/api/serviceenginegroup/seg-2"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "hb_status": {"num_hb_misses": 1}},
                    }
                ],
            },
            "/api/serviceenginegroup?fields=max_vs_per_se&page_size=200": {
                "count": 2,
                "next": "https://avi-ctrl.example.test/api/serviceenginegroup?fields=max_vs_per_se&page=2&page_size=200",
                "results": [{"uuid": "seg-1", "max_vs_per_se": 10}],
            },
            "/api/serviceenginegroup?fields=max_vs_per_se&page=2&page_size=200": {
                "count": 2,
                "results": [{"uuid": "seg-2", "max_vs_per_se": 4}],
            },
            "/api/pool-inventory?page_size=200": {
                "count": 2,
                "next": "https://avi-ctrl.example.test/api/pool-inventory?page=2&page_size=200",
                "results": [
                    {
                        "config": {"uuid": "pool-1", "name": "pool-one"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "num_servers": 1, "num_servers_enabled": 1, "num_servers_up": 1},
                    }
                ],
            },
            "/api/pool-inventory?page=2&page_size=200": {
                "count": 2,
                "results": [
                    {
                        "config": {"uuid": "pool-2", "name": "pool-two"},
                        "runtime": {"oper_status": {"state": "OPER_UP"}, "num_servers": 2, "num_servers_enabled": 2, "num_servers_up": 2},
                    }
                ],
            },
            "/api/alert?page_size=100": {
                "count": 2,
                "next": "https://avi-ctrl.example.test/api/alert?page=2&page_size=100",
                "results": [{"level": "ALERT_HIGH"}],
            },
            "/api/alert?page=2&page_size=100": {
                "count": 2,
                "results": [{"level": "ALERT_HIGH"}, {"level": "ALERT_LOW"}],
            },
            "/api/serviceengine?page_size=200": {
                "count": 2,
                "next": "https://avi-ctrl.example.test/api/serviceengine?page=2&page_size=200",
                "results": [{"uuid": "se-1", "name": "avi-se-01"}],
            },
            "/api/serviceengine?page=2&page_size=200": {
                "count": 2,
                "results": [{"uuid": "se-2", "name": "avi-se-02"}],
            },
        }
        analytics_payload = {
            "results": [
                {
                    "entity_uuid": "se-2",
                    "series": [
                        {"header": {"name": "se_if.avg_rx_pkts", "obj_id": "eth0", "tenant_uuid": "admin"}, "data": [{"value": 12.0}]}
                    ],
                }
            ]
        }

        def fake_get_authed(path: str, tenant: str, accept: str) -> bytes:
            if path.startswith("/api/analytics/metrics/serviceengine?"):
                return json.dumps(analytics_payload).encode("utf-8")
            return json.dumps(json_pages[path]).encode("utf-8")

        with mock.patch.object(client, "_get_authed", side_effect=fake_get_authed):
            inv_text = client.fetch_inventory_metrics(tenant="admin")
            se_if_text = client.fetch_se_interface_metrics(tenant="admin")

        self.assertIn('avi_vs_total_count{type="controller", tenant="admin"} 2', inv_text)
        self.assertIn('avi_vs_up_count{type="controller", tenant="admin"} 1', inv_text)
        self.assertIn('avi_vs_oper_status{uuid="vs-2", type="virtualservice", tenant="admin", name="vs-two", state="OPER_DOWN"} 0', inv_text)
        self.assertIn('avi_vs_hosted_on_se{uuid="vs-1", type="virtualservice", tenant="admin", name="vs-one", se_name="avi-se-02", primary="true"} 1', inv_text)
        self.assertIn('avi_se_total_count{type="controller", tenant="admin"} 2', inv_text)
        self.assertIn('avi_se_up_count{type="controller", tenant="admin"} 2', inv_text)
        self.assertIn('avi_se_vs_capacity_used_percent{uuid="se-2", type="serviceengine", tenant="admin", name="avi-se-02"} 25.00', inv_text)
        self.assertIn('avi_pool_servers_up{uuid="pool-2", type="pool", tenant="admin", name="pool-two"} 2', inv_text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_HIGH"} 2', inv_text)
        self.assertIn('avi_controller_alerts_count{type="controller", level="ALERT_LOW"} 1', inv_text)
        self.assertIn('avi_se_interface_rx_pps{uuid="se-2", type="serviceengine", tenant="admin", name="avi-se-02", interface="eth0"} 12.000000', se_if_text)

    def test_pagination_rejects_cross_origin_loops_and_page_overflow(self) -> None:
        for bad_next in (
            "https://other-host.example.test/api/pool-inventory?page=2",
            "http://avi-ctrl.example.test/api/pool-inventory?page=2",
            "//avi-ctrl.example.test/api/pool-inventory?page=2",
            "https://avi-ctrl.example.test/login",
            "/api/../login",
        ):
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_next}"):
                avi_exporter.resolve_next_page_path(bad_next, "avi-ctrl.example.test")

        client = avi_exporter.AviMetricsClient(
            controller="avi-ctrl.example.test",
            username="prometheus-ro",
            password="synthetic-password",
        )
        with mock.patch.object(
            client,
            "_get_json",
            side_effect=lambda path, tenant: {"results": [{"id": path}], "next": "https://avi-ctrl.example.test/api/pool?page=1"},
        ):
            with self.assertRaisesRegex(RuntimeError, "loop"):
                client._get_paginated_json("/api/pool?page=1", "admin", max_pages=5)

        def endless_pages(path: str, tenant: str) -> dict:
            page_num = int(path.split("page=")[-1])
            return {"results": [{"page": page_num}], "next": f"https://avi-ctrl.example.test/api/pool?page={page_num + 1}"}

        with mock.patch.object(client, "_get_json", side_effect=endless_pages):
            with self.assertRaisesRegex(RuntimeError, "exceeded 3 pages"):
                client._get_paginated_json("/api/pool?page=1", "admin", max_pages=3)

    def test_alert_rules_guard_missing_se_healthscores(self) -> None:
        rules_path = Path(__file__).resolve().parent.parent / "alerting" / "avi-alert-rules.yml"
        rules_text = rules_path.read_text(encoding="utf-8")
        self.assertIn("uid: avi-no-healthy-se", rules_text)
        self.assertNotIn("or (0 * max by (instance) (avi_se_total_count))'", rules_text)
        self.assertIn(
            'count by (instance) (avi_healthscore_health_score_value{type="serviceengine"}) >= max by (instance) (avi_se_up_count)',
            rules_text,
        )
        self.assertIn("uid: avi-se-healthscore-missing", rules_text)

    def test_blocks_writes_and_arbitrary_paths(self) -> None:
        client = FakeAviClient()
        port = self._start_server(client)

        for method in ("POST", "PUT", "PATCH", "DELETE"):
            status, _ = self._req(port, method, "/metrics/controller")
            self.assertEqual(status, 405, f"expected 405 for {method}")

        for bad_path in ("/", "/api/pool", "/api/user", "/metrics/user", "/metrics/controller/extra"):
            status, _ = self._req(port, "GET", bad_path)
            self.assertEqual(status, 404, f"expected 404 for {bad_path}")
        self.assertEqual(client.calls, [])

    def test_upstream_failure_returns_502_without_crashing(self) -> None:
        client = FakeAviClient(fail=True)
        port = self._start_server(client)
        status, body = self._req(port, "GET", "/metrics/controller")
        self.assertEqual(status, 502)
        self.assertIn("upstream error", body)

    def test_f04_blocked_wfile_write_does_not_hold_cache_lock(self) -> None:
        client = FakeAviClient()
        base_cls = avi_exporter.make_handler(client, cache_ttl=60.0)
        entered_write = threading.Event()
        release_write = threading.Event()
        block_slow_a = [False]

        class BlockingWriteHandler(base_cls):
            def _send_text(
                self,
                status: int,
                text: str,
                content_type: str = "text/plain; charset=utf-8",
            ) -> None:
                if block_slow_a[0] and 'tenant="slow-a"' in text and not entered_write.is_set():
                    orig_write = self.wfile.write

                    def slow_write(data: bytes):
                        entered_write.set()
                        release_write.wait(5)
                        return orig_write(data)

                    self.wfile.write = slow_write  # type: ignore[method-assign]
                super()._send_text(status, text, content_type)

        server = ThreadingHTTPServer(("127.0.0.1", 0), BlockingWriteHandler)
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]

        # Prime key A in cache
        status_prime, _ = self._req(port, "GET", "/metrics/controller?tenant=slow-a")
        self.assertEqual(status_prime, 200)

        # Trigger a cached read on key A whose wfile.write blocks
        block_slow_a[0] = True
        slow_result: list[tuple[int, str]] = []
        slow_done = threading.Event()

        def fetch_slow_a() -> None:
            try:
                slow_result.append(self._req(port, "GET", "/metrics/controller?tenant=slow-a"))
            finally:
                slow_done.set()

        t = threading.Thread(target=fetch_slow_a, daemon=True)
        t.start()
        try:
            self.assertTrue(entered_write.wait(3), "cached response never entered wfile.write")
            self.assertFalse(slow_done.is_set())

            # Concurrent cache miss/write AND cache hit/read on key B must complete without blocking
            status_b1, body_b1 = self._req(port, "GET", "/metrics/pool?tenant=fast-b")
            self.assertEqual(status_b1, 200)
            self.assertIn('tenant="fast-b"', body_b1)

            calls_after_b1 = len(client.calls)
            status_b2, body_b2 = self._req(port, "GET", "/metrics/pool?tenant=fast-b")
            self.assertEqual(status_b2, 200)
            self.assertEqual(body_b2, body_b1)
            self.assertEqual(len(client.calls), calls_after_b1)
        finally:
            release_write.set()

        self.assertTrue(slow_done.wait(3))
        t.join(timeout=2)
        self.assertEqual(slow_result[0][0], 200)

    def test_f05_cache_evicts_expired_and_caps_at_64_entries(self) -> None:
        client = FakeAviClient()
        fake_now = [100.0]
        handler_cls = avi_exporter.make_handler(client, cache_ttl=10.0)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]

        with mock.patch.object(avi_exporter.time, "monotonic", side_effect=lambda: fake_now[0]):
            # Insert 10 keys at t=100.0
            for i in range(10):
                status, _ = self._req(port, "GET", f"/metrics/controller?tenant=exp-{i}")
                self.assertEqual(status, 200)
            self.assertEqual(len(handler_cls._cache), 10)

            # Advance past TTL (100.0 + 10.0 < 115.0) and insert 1 fresh key -> expired keys evicted
            fake_now[0] = 115.0
            status, _ = self._req(port, "GET", "/metrics/controller?tenant=fresh")
            self.assertEqual(status, 200)
            self.assertEqual(set(handler_cls._cache.keys()), {("controller", "fresh")})

            # Insert 80 distinct non-expired tenant keys -> bounded at 64, oldest evicted
            for i in range(80):
                fake_now[0] = 200.0 + (i * 0.05)
                status, _ = self._req(port, "GET", f"/metrics/controller?tenant=t-{i:03d}")
                self.assertEqual(status, 200)
                self.assertLessEqual(len(handler_cls._cache), 64)

            self.assertEqual(len(handler_cls._cache), 64)
            self.assertNotIn(("controller", "fresh"), handler_cls._cache)
            for evicted_idx in range(16):
                self.assertNotIn(("controller", f"t-{evicted_idx:03d}"), handler_cls._cache)
            for kept_idx in range(16, 80):
                self.assertIn(("controller", f"t-{kept_idx:03d}"), handler_cls._cache)

    def test_403_does_not_relogin_and_401_login_failure_backs_off(self) -> None:
        client = avi_exporter.AviMetricsClient(
            controller="avi-ctrl.example.test",
            username="prometheus-ro",
            password="  leading-and-trailing-space-pw  ",
        )
        calls: list[tuple[str, str]] = []

        def fake_request(method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
            calls.append((method, path))
            if path == "/login":
                payload = json.loads((body or b"{}").decode("utf-8"))
                self.assertEqual(payload["password"], "  leading-and-trailing-space-pw  ")
                client._cookies["sessionid"] = "sess-valid"
                return 200, b'{"ok":true}'
            if path == "/api/licensing/ledger/details":
                return 403, b'{"error":"forbidden"}'
            return 200, b'{"Version":"32.1.4"}'

        with mock.patch.object(client, "_request", side_effect=fake_request):
            self.assertEqual(client._get_json("/api/cluster/version", "admin"), {"Version": "32.1.4"})
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                client._get_json("/api/licensing/ledger/details", "admin")

        # Only ONE /login call occurred; 403 did NOT clear cookies or trigger a second /login
        self.assertEqual([c for c in calls if c == ("POST", "/login")], [("POST", "/login")])
        self.assertEqual(client._cookies.get("sessionid"), "sess-valid")

        # Verify /login 401 exponential backoff prevents login storms
        bad_client = avi_exporter.AviMetricsClient(
            controller="avi-ctrl.example.test",
            username="prometheus-ro",
            password="wrong",
        )
        login_posts = [0]
        fake_clock = [500.0]

        def fail_login(method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
            login_posts[0] += 1
            return 401, b'{"error":"invalid credentials"}'

        with (
            mock.patch.object(bad_client, "_request", side_effect=fail_login),
            mock.patch.object(avi_exporter.time, "monotonic", side_effect=lambda: fake_clock[0]),
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                bad_client._get_authed("/api/cluster/version", "admin", "application/json")
            self.assertEqual(login_posts[0], 1)

            # Immediate second scrape during cooldown is suppressed without hitting /login again
            fake_clock[0] = 505.0
            with self.assertRaisesRegex(RuntimeError, "suppressed"):
                bad_client._get_authed("/api/cluster/version", "admin", "application/json")
            self.assertEqual(login_posts[0], 1)

            # After 15s cooldown expires, one retry is permitted
            fake_clock[0] = 516.0
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                bad_client._get_authed("/api/cluster/version", "admin", "application/json")
            self.assertEqual(login_posts[0], 2)

    def test_tenant_validation_allowlist_and_singleflight_coalescing(self) -> None:
        client = FakeAviClient()
        handler_cls = avi_exporter.make_handler(
            client,
            cache_ttl=60.0,
            allowed_tenants=frozenset({"admin", "team-a"}),
        )
        server = avi_exporter._DaemonThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]

        self.assertEqual(handler_cls.timeout, 30)
        self.assertTrue(server.daemon_threads)

        # Invalid tenant syntax -> 400
        status_bad, _ = self._req(port, "GET", "/metrics/pool?tenant=bad%20tenant!")
        self.assertEqual(status_bad, 400)

        # Valid syntax but not in allowlist -> 403
        status_unauth, _ = self._req(port, "GET", "/metrics/pool?tenant=team-b")
        self.assertEqual(status_unauth, 403)
        self.assertEqual(client.calls, [])

        # Concurrent cache misses for the same allowlisted key coalesce into 1 upstream fetch
        entered = threading.Event()
        release = threading.Event()

        def slow_fetch(entity: str, tenant: str | None = None) -> str:
            client.calls.append((entity, tenant))
            entered.set()
            release.wait(3)
            return f'avi_test_metric{{type="{entity}",tenant="{tenant}"}} 1.0\n'

        results: list[tuple[int, str]] = []
        with mock.patch.object(client, "fetch_metrics", side_effect=slow_fetch):
            t1 = threading.Thread(target=lambda: results.append(self._req(port, "GET", "/metrics/pool?tenant=team-a")))
            t2 = threading.Thread(target=lambda: results.append(self._req(port, "GET", "/metrics/pool?tenant=team-a")))
            t1.start()
            self.assertTrue(entered.wait(2))
            t2.start()
            threading.Event().wait(0.05)
            release.set()
            t1.join(timeout=3)
            t2.join(timeout=3)

        self.assertEqual(len(results), 2)
        self.assertEqual([s for s, _ in results], [200, 200])
        self.assertEqual(client.calls, [("pool", "team-a")])



if __name__ == "__main__":
    unittest.main()
