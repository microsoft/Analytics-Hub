import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "youtube_snapshot", ROOT / "scripts" / "snapshot_youtube_analytics.py"
)
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)
TARGET = snapshot.DEFAULT_CHANNEL_ID


class ChannelAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "youtube.sqlite"
        self.output = Path(self.temp.name) / "youtube.json"
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "YOUTUBE_CLIENT_ID": "example-client",
            "YOUTUBE_CLIENT_SECRET": "example-secret",
            "YOUTUBE_REFRESH_TOKEN": "example-refresh",
            "YOUTUBE_INCLUDE_REVENUE": "false",
        }))
        self.stack.enter_context(patch("sys.argv", [
            "snapshot_youtube_analytics.py", "--channel-id", TARGET,
            "--lookback-days", "30",
        ]))
        self.stack.enter_context(patch.object(snapshot, "OUT_DB", self.db))
        self.stack.enter_context(patch.object(snapshot, "OUT_JSON", self.output))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.object(
            snapshot, "refresh_access_token", return_value="example-access"
        ))
        self.scopes = self.stack.enter_context(patch.object(
            snapshot, "validate_access_token_scopes"
        ))
        self.metadata = self.stack.enter_context(patch.object(
            snapshot, "fetch_current_channel_snapshot",
            return_value={"channel": {"id": TARGET, "publishedAt": "2026-07-01"}, "videos": []},
        ))
        self.stack.enter_context(patch.object(snapshot, "fetch_video_metadata", return_value={}))
        self.api = self.stack.enter_context(patch.object(
            snapshot, "api_json",
            side_effect=AssertionError("Unexpected channel-identity API request"),
        ))

    def report(self, token, **kwargs):
        self.assertEqual(token, "example-access")
        self.assertEqual(kwargs["channel_id"], TARGET)
        dimensions = kwargs.get("dimensions")
        columns = ([dimensions] if dimensions else []) + snapshot.BASE_METRICS
        prefix = ([kwargs["end_date"]] if dimensions == "day" else
                  ["example-video"] if dimensions == "video" else [])
        return {
            "columnHeaders": [{"name": name} for name in columns],
            "rows": [prefix + [7, 14, 2, 1, 120, 50]],
        }

    def test_target_report_access_does_not_require_mine_channel_membership(self):
        with patch.object(snapshot, "query_report", side_effect=self.report) as reports:
            self.assertEqual(snapshot.main(), 0)
        self.scopes.assert_called_once_with("example-access")
        self.api.assert_not_called()
        first = reports.call_args_list[0].kwargs
        self.assertEqual(first["channel_id"], TARGET)
        self.assertEqual(first["dimensions"], "day")
        payload = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(payload["source"]["channelId"], TARGET)
        self.assertEqual(payload["summary"]["views"], 7)
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT views FROM youtube_daily").fetchone()[0], 7)

    def test_forbidden_target_report_preserves_existing_outputs(self):
        self.output.write_text("existing JSON", encoding="utf-8")
        self.db.write_bytes(b"existing database")
        with patch.object(snapshot, "query_report", side_effect=RuntimeError("HTTP 403")):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                snapshot.main()
        self.metadata.assert_not_called()
        self.assertEqual(self.output.read_text(encoding="utf-8"), "existing JSON")
        self.assertEqual(self.db.read_bytes(), b"existing database")

    def test_authorized_empty_report_is_not_mistaken_for_denied_access(self):
        with patch.object(snapshot, "query_report", return_value={
            "columnHeaders": [{"name": "views"}], "rows": [],
        }):
            self.assertEqual(snapshot.main(), 0)
        payload = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(payload["source"]["channelId"], TARGET)
        self.assertEqual(payload["days"], [])
        self.assertEqual(payload["summary"]["views"], 0)
        self.metadata.assert_called_once_with("example-access", TARGET)

    def test_missing_scopes_still_stop_before_report_or_output(self):
        self.scopes.side_effect = RuntimeError("Missing required OAuth scope")
        with patch.object(snapshot, "query_report") as reports:
            with self.assertRaisesRegex(RuntimeError, "Missing required OAuth scope"):
                snapshot.main()
        reports.assert_not_called()
        self.metadata.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
