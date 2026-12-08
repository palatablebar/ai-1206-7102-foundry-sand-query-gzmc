"""End-to-end tests covering orchestrator flows, CLI subcommands, and HTTP JSON API."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from foundry_sand_query.cli import main as cli_main
from foundry_sand_query.sand_orchestrator import FoundrySandOrchestrator
from foundry_sand_query.server import create_http_server


class TestEndToEndFoundrySand(unittest.TestCase):
    """End-to-end integration tests across orchestrator, CLI, and HTTP server."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "e2e.sqlite3"
        self.orch = FoundrySandOrchestrator(
            db_path=self.db_path,
            fallback_dir=Path(self.tmp_dir.name) / "fallback",
        )

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_orchestrator_demo_and_degraded_pipelines_succeed(self) -> None:
        demo_out = self.orch.run_demo()
        self.assertEqual(demo_out["mode"], "demo")
        self.assertIn("FS-QTZ-50100-STD", demo_out["steel_query"]["blocked_skus"])
        self.assertTrue(len(demo_out["iron_query"]["recommended"]) >= 2)
        top_iron_skus = [item["item_id"] for item in demo_out["iron_query"]["recommended"][:2]]
        self.assertIn("FS-QTZ-70140-LN", top_iron_skus)
        self.assertTrue(demo_out["ledger_verification"]["valid"])

        deg_out = self.orch.run_degraded()
        self.assertEqual(deg_out["mode"], "degraded")
        self.assertGreaterEqual(deg_out["dirty_case_count"], 5)
        self.assertIsNotNone(deg_out["stale_version_conflict"])
        self.assertTrue(deg_out["atomic_export_degraded"]["degraded"])

    def test_cli_expand_canary_and_bench_subcommands(self) -> None:
        rc_expand = cli_main(
            [
                "--db-path",
                str(self.db_path),
                "expand",
                "--query",
                "50/100目宝珠砂 高锰钢 1560℃",
                "--alloy",
                "高锰钢",
                "--temp-c",
                "1560",
            ]
        )
        self.assertEqual(rc_expand, 0)
        rc_canary = cli_main(["--db-path", str(self.db_path), "canary", "--action", "status"])
        self.assertEqual(rc_canary, 0)
        rc_bench = cli_main(["--db-path", str(self.db_path), "bench", "--k", "3"])
        self.assertEqual(rc_bench, 0)

    def test_http_healthz_routes_and_sand_api_endpoints(self) -> None:
        server = create_http_server(host="127.0.0.1", port=0, orchestrator=self.orch)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/routes", timeout=3) as resp:
                routes = json.loads(resp.read().decode("utf-8"))
                paths = {r["path"] for r in routes["routes"]}
                self.assertIn("/api/sand/expand", paths)
                self.assertIn("/api/binder/publish", paths)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sand/expand",
                data=json.dumps({"query": "50/100目宝珠砂 高锰钢 1560℃", "pouring_temp_c": 1560}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                expanded = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(expanded["calibration"]["ood_rejected"])
                self.assertTrue(len(expanded["recommended"]) >= 1)
                self.assertNotEqual(expanded["recommended"][0]["item_id"], "FS-QTZ-50100-STD")
        finally:
            server.shutdown()
            server.server_close()

    def test_http_binder_publish_canary_rollback_and_ledger_routes(self) -> None:
        server = create_http_server(host="127.0.0.1", port=0, orchestrator=self.orch)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path: str, payload: dict[str, object]) -> dict[str, object]:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            pub = post("/api/binder/publish", {"expected_version": 1, "edition_tag": "v2-api", "canary_ratio": 25})
            self.assertEqual(pub["state"]["canary_version"], 2)
            sw = post("/api/binder/canary", {"expected_version": 1, "canary_version": 2, "canary_ratio": 100})
            self.assertEqual(sw["state"]["active_version"], 2)
            rb = post("/api/binder/rollback", {"expected_version": 2, "target_version": 1})
            self.assertEqual(rb["state"]["active_version"], 3)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/binder/state", timeout=3) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st["state"]["active_version"], 3)
                self.assertGreaterEqual(st["downstream_invalidations"]["resin_syngraph"], 3)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ledger/entries", timeout=3) as resp:
                ldg = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ldg["verification"]["valid"])
                self.assertGreaterEqual(len(ldg["entries"]), 3)
        finally:
            server.shutdown()
            server.server_close()

    def test_http_grain_norm_policy_check_and_bench_routes(self) -> None:
        server = create_http_server(host="127.0.0.1", port=0, orchestrator=self.orch)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path: str, payload: dict[str, object]) -> dict[str, object]:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            gn = post("/api/sand/grain-norm", {"query": "70/140目低氮酚醛树脂砂 球铁 1390℃"})
            self.assertEqual(gn["grain_norm"]["sieve"]["fine_mesh"], 140)
            pc = post("/api/sand/policy-check", {"alloy_context": "高锰钢", "pouring_temp_c": 1570})
            self.assertGreaterEqual(pc["blocked_count"], 3)
            ev = post("/api/bench/evaluate", {"k": 5})
            self.assertEqual(ev["bucket_counts"]["EMPTY_RELEVANT_SET"], 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_http_malformed_json_and_missing_fields_return_400_json(self) -> None:
        server = create_http_server(host="127.0.0.1", port=0, orchestrator=self.orch)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            bad_json_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sand/expand",
                data=b"{broken-json",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx1:
                urllib.request.urlopen(bad_json_req, timeout=3)
            self.assertEqual(ctx1.exception.code, 400)
            err1 = json.loads(ctx1.exception.read().decode("utf-8"))
            self.assertEqual(err1["code"], "BAD_REQUEST")

            missing_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/sand/policy-check",
                data=json.dumps({"alloy_context": "灰铁"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(missing_req, timeout=3)
            self.assertEqual(ctx2.exception.code, 400)
            err2 = json.loads(ctx2.exception.read().decode("utf-8"))
            self.assertIn("pouring_temp_c", err2["error"])
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_demo_and_degraded_return_zero(self) -> None:
        self.assertEqual(cli_main(["demo"]), 0)
        self.assertEqual(cli_main(["degraded"]), 0)


if __name__ == "__main__":
    unittest.main()
