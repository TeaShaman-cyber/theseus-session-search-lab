"""Protect the native Neon read-only query configuration, not token permissions."""
import json
from pathlib import Path
import unittest

from scripts.neon_heartbeat import TARGETS


class NativeNeonRulesTests(unittest.TestCase):
    def test_exact_native_rule_scope(self):
        manifest = json.loads(
            (Path(__file__).resolve().parents[1] / "grafana" /
             "neon-management-recording-rules.json").read_text()
        )
        self.assertEqual(manifest["title"], "theseus-neon-monitoring")
        self.assertEqual(manifest["interval"], 180)
        self.assertNotIn("folderUid", manifest)
        rules = {r["uid"]: r for r in manifest["rules"]}
        self.assertEqual(len(manifest["rules"]), 18)
        self.assertEqual(len(rules), 18)
        for shard, project, _, endpoint in TARGETS:
            base = f"https://console.neon.tech/api/v2/projects/{project}"
            for suffix, metric, url, root, column in (
                ("active", "compute_active", f"{base}/endpoints/{endpoint}",
                 ('[.endpoint | {active: (if .current_state == "active" then 1 '
                 'elif .current_state == "idle" then 0 else null end)}]'), "active"),
                ("cu", "compute_usage_seconds", base, "[.project]",
                 "compute_time_seconds"),
                ("uptime", "active_time_seconds", base, "[.project]",
                 "active_time_seconds"),
            ):
                uid = f"theseus-neon-{suffix}-{shard}"
                rule = rules[uid]
                self.assertEqual(rule["title"], uid)
                self.assertEqual(rule["ruleGroup"], manifest["title"])
                self.assertEqual(rule["labels"], {
                    "shard_id": shard, "source": "neon_management_api"})
                self.assertEqual(rule["record"], {
                    "metric": f"theseus_neon_{metric}", "from": "A",
                    "target_datasource_uid": "grafanacloud-prom"})
                self.assertFalse(rule["isPaused"])
                self.assertEqual(rule["for"], "0s")
                self.assertEqual(set(rule), {
                    "uid", "title", "ruleGroup", "for", "labels", "data",
                    "record", "isPaused"})
                self.assertEqual(len(rule["data"]), 1)
                query = rule["data"][0]
                self.assertEqual(query["datasourceUid"], "theseus-neon-monitoring")
                self.assertEqual(query["model"], {
                    "refId": "A", "datasource": {
                        "uid": "theseus-neon-monitoring",
                        "type": "yesoreyeram-infinity-datasource"},
                    "type": "json", "source": "url", "parser": "jq-backend",
                    "format": "table", "url": url,
                    "url_options": {"method": "GET"}, "root_selector": root,
                    "columns": [{"selector": column, "text": column, "type": "number"}],
                    "intervalMs": 60000, "maxDataPoints": 1})
