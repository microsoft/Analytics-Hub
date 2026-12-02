import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("traffic_snapshot", ROOT / "scripts" / "snapshot_traffic.py")
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)
TRAFFIC = [{"metricName": "Traffic", "information": [{
    "Url": "https://microsoft.github.io/Analytics-Hub/tools/cowork-credit-forecasting/",
    "totalSessionCount": 2, "totalBotSessionCount": 0,
}]}]


class DailyUrlSnapshotTests(unittest.TestCase):
    def run_collector(self, daily_response):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "traffic.json"
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            output.write_text(json.dumps({"sites": {"analytics-hub": {
                "dailySnapshotsByUrl": {today: TRAFFIC},
            }}}), encoding="utf-8")
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"CLARITY_TEST_TOKEN": "example-token"}))
                stack.enter_context(patch.object(snapshot, "OUTPUT", output))
                stack.enter_context(patch.object(snapshot, "REPOS", []))
                stack.enter_context(patch.object(snapshot, "CLARITY_SITES", {
                    "analytics-hub": ("example-project", "CLARITY_TEST_TOKEN"),
                }))
                stack.enter_context(patch.object(snapshot, "MIN_URLS_PER_SITE", {"analytics-hub": 1}))
                fetch = stack.enter_context(patch.object(
                    snapshot, "fetch_clarity", side_effect=[TRAFFIC, TRAFFIC, TRAFFIC, daily_response, TRAFFIC],
                ))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                result = snapshot.main()
            payload = json.loads(output.read_text(encoding="utf-8"))
            return result, fetch.call_args_list, payload, today

    def test_five_calls_store_url_blocks_without_changing_legacy_series(self):
        result, calls, payload, today = self.run_collector(TRAFFIC)
        self.assertEqual(result, 0)
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[-2], call("example-token", by_url=True, num_days=1))
        self.assertEqual(calls[-1], call("example-token", by_url=True, num_days=2))
        site = payload["sites"]["analytics-hub"]
        for key in ["snapshots", "snapshotsByUrl", "dailySnapshots", "dailySnapshotsByUrl", "twoDaySnapshotsByUrl"]:
            self.assertEqual(site[key][today], TRAFFIC)

    def test_failed_daily_url_export_fails_loud_and_preserves_last_good_capture(self):
        result, _, payload, today = self.run_collector(None)
        self.assertNotEqual(result, 0)
        self.assertEqual(payload["sites"]["analytics-hub"]["dailySnapshotsByUrl"][today], TRAFFIC)

    def test_success_shaped_payload_without_traffic_is_not_stored(self):
        result, _, payload, today = self.run_collector([{"metricName": "ScrollDepth", "information": []}])
        self.assertNotEqual(result, 0)
        self.assertEqual(payload["sites"]["analytics-hub"]["dailySnapshotsByUrl"][today], TRAFFIC)


if __name__ == "__main__":
    unittest.main()
