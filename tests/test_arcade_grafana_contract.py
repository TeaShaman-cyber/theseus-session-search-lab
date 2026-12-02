"""Non-secret, fixed-scope Arcade monitoring and combined dashboard contract."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / "grafana"


class ArcadeGrafanaContract(unittest.TestCase):
    def test_native_scope_and_window(self):
        manifest = json.loads((ROOT / "arcade-recording-rules.json").read_text())
        self.assertEqual(manifest["title"], "theseus-arcade-monitoring")
        self.assertEqual(manifest["interval"], 180)
        self.assertEqual(len(manifest["rules"]), 5)
        names = set()
        metrics = set()
        for rule in manifest["rules"]:
            names.add(rule["uid"])
            metrics.add(rule["record"]["metric"])
            self.assertEqual(rule["ruleGroup"], manifest["title"])
            self.assertEqual(rule["labels"], {
                "source": "arcade_tool_executions", "toolkit": "TheseusSessionSearch"})
            self.assertEqual(rule["record"]["from"], "A")
            self.assertEqual(rule["record"]["target_datasource_uid"], "grafanacloud-prom")
            self.assertEqual(len(rule["data"]), 1)
            q = rule["data"][0]
            self.assertEqual(q["relativeTimeRange"], {"from": 900, "to": 0})
            self.assertEqual(q["datasourceUid"], "theseus-arcade-monitoring")
            model = q["model"]
            self.assertEqual(model["parser"], "jq-backend")
            self.assertEqual(model["source"], "url")
            self.assertEqual(model["url_options"], {"method": "GET"})
            self.assertTrue(model["url"].startswith(
                "https://api.arcade.dev/v1/orgs/__ARCADE_ORG_ID__/projects/"
                "__ARCADE_PROJECT_ID__/tool_executions"))
            self.assertIn("toolkit_name=TheseusSessionSearch", model["url"])
            self.assertIn("start_time=${__timeFrom:date:iso}", model["url"])
            self.assertIn("end_time=${__timeTo:date:iso}", model["url"])
            self.assertNotIn("include_inputs", model["url"])
            self.assertNotIn("include_outputs", model["url"])
            self.assertEqual(model["columns"], [
                {"selector": "value", "text": "value", "type": "number"}])
            if "duration" in rule["record"]["metric"]:
                self.assertIn("&limit=100", model["url"])
                self.assertIn("incomplete page", model["root_selector"])
                self.assertIn("else [] end", model["root_selector"])
        self.assertEqual(names, {f"theseus-arcade-{s}" for s in (
            "total", "success", "failure", "mean", "max")})
        self.assertEqual(metrics, {f"theseus_arcade_{s}" for s in (
            "executions_15m", "successful_15m", "failed_15m",
            "completed_mean_duration_seconds_15m",
            "completed_max_duration_seconds_15m")})

    def test_combined_dashboard_is_separate_and_scoped(self):
        dashboard = json.loads((ROOT / "session-search-observability.json").read_text())
        self.assertEqual(dashboard["uid"], "session-search-observability")
        self.assertEqual(len(dashboard["panels"]), 9)
        self.assertEqual(len({p["id"] for p in dashboard["panels"]}), 9)
        self.assertEqual({p["datasource"]["uid"] for p in dashboard["panels"]},
                         {"grafanacloud-prom", "grafanacloud-traces"})
        for panel in dashboard["panels"]:
            for target in panel["targets"]:
                self.assertEqual(target["datasource"], panel["datasource"])
                if panel["datasource"]["type"] == "tempo":
                    self.assertIn('resource.deployment.environment.name="issue137-candidate"',
                                  target["query"])
                else:
                    self.assertTrue(target["expr"].startswith(("theseus_neon_", "theseus_arcade_")))
        router = next(p for p in dashboard["panels"] if p["id"] == 5)
        self.assertEqual(len(router["targets"]), 2)
        self.assertIn("quantile_over_time(duration, 0.5)", router["targets"][0]["query"])
        self.assertIn("quantile_over_time(duration, 0.95)", router["targets"][1]["query"])
        for panel in dashboard["panels"]:
            if panel["datasource"]["type"] == "tempo":
                for target in panel["targets"]:
                    self.assertNotIn("quantile_over_time(duration, .5, .95)", target["query"])

        outcome = next(p for p in dashboard["panels"] if p["id"] == 9)
        self.assertEqual(len(outcome["targets"]), 1)
        self.assertEqual(outcome["targets"][0]["query"],
                         '{resource.service.name="session-search-router" && '
                         'resource.deployment.environment.name="issue137-candidate" && '
                         'name="session_search.mcp" && '
                         'span.session_search.result_status =~ "FOUND|NO_SIGNAL|PARTIAL"} '
                         '| count_over_time() by (span.session_search.result_status)')
        self.assertIn("observed", outcome["description"].lower())
