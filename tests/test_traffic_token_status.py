import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("traffic_snapshot", ROOT / "scripts" / "snapshot_traffic.py")
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)
REPO = "microsoft/Analytics-Hub"
EXPIRY = "2026-12-14T18:59:44Z"


class TokenStatusTests(unittest.TestCase):
    def test_only_expiry_header_is_captured(self):
        response = MagicMock()
        response.status = 200
        response.headers = {
            "github-authentication-token-expiration": "2026-12-14 18:59:44 UTC",
            "authorization": "never-publish-this",
        }
        response.read.return_value = b'{"views": []}'
        response.__enter__.return_value = response
        headers = {}
        with patch.object(snapshot.request, "urlopen", return_value=response):
            status, data = snapshot._get_json("https://api.github.com/example", {}, headers)
        self.assertEqual(status, 200)
        self.assertEqual(data, {"views": []})
        self.assertEqual(headers, {"tokenExpiry": "2026-12-14 18:59:44 UTC"})

    def collect(self, expiry="2026-12-14 18:59:44 UTC", status=200):
        def get_json(url, headers, response_headers=None):
            if response_headers is not None and expiry:
                response_headers["tokenExpiry"] = expiry
            return status, {} if status == 200 else None
        with patch.object(snapshot, "_get_json", side_effect=get_json):
            with contextlib.redirect_stderr(io.StringIO()):
                return snapshot.fetch_traffic(REPO)

    def test_header_becomes_safe_iso_metadata(self):
        traffic, failures = self.collect()
        self.assertEqual(failures, [])
        self.assertEqual(traffic["tokenStatus"]["expiresAt"], EXPIRY)
        self.assertEqual(traffic["tokenStatus"]["apiStatus"], 200)
        self.assertIsNotNone(datetime.fromisoformat(traffic["tokenStatus"]["checkedAt"]))

    def test_missing_and_invalid_headers_are_unknown_not_guessed(self):
        for expiry in [None, "not-a-date"]:
            traffic, _ = self.collect(expiry=expiry)
            self.assertIsNone(traffic["tokenStatus"]["expiresAt"])

    def test_other_repo_tokens_do_not_supply_org_expiry(self):
        with patch.object(snapshot, "_get_json", return_value=(200, {})):
            traffic, _ = snapshot.fetch_traffic("jordankingisalive/CopilotROICalculator")
        self.assertNotIn("tokenStatus", traffic)

    def run_main(self, api_status, expiry):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "traffic.json"
            output.write_text(json.dumps({
                "trafficToken": {"expiresAt": EXPIRY},
                "repos": {REPO: {"lastTrafficSync": "2026-12-01"}},
            }), encoding="utf-8")
            traffic = {"tokenStatus": {
                "apiStatus": api_status, "expiresAt": expiry,
                "checkedAt": datetime.now(timezone.utc).isoformat(),
            }}
            failures = [] if api_status == 200 else [("views", api_status)]
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(snapshot, "OUTPUT", output))
                stack.enter_context(patch.object(snapshot, "REPOS", [REPO]))
                stack.enter_context(patch.object(snapshot, "CLARITY_SITES", {}))
                stack.enter_context(patch.object(snapshot, "fetch_repo_meta", return_value=None))
                stack.enter_context(patch.object(snapshot, "fetch_releases", return_value=None))
                stack.enter_context(patch.object(snapshot, "fetch_traffic", return_value=(traffic, failures)))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                snapshot.main()
            return json.loads(output.read_text(encoding="utf-8"))

    def test_failed_checks_preserve_last_expiry_without_faking_a_traffic_sync(self):
        payload = self.run_main(401, None)
        self.assertEqual(payload["trafficToken"]["expiresAt"], EXPIRY)
        self.assertEqual(payload["trafficToken"]["apiStatus"], 401)
        self.assertEqual(payload["repos"][REPO]["lastTrafficSync"], "2026-12-01")

    def test_rotation_replaces_expiry_and_missing_header_clears_old_expiry(self):
        for expiry in ["2026-12-21T18:59:44Z", None]:
            payload = self.run_main(200, expiry)
            self.assertEqual(payload["trafficToken"]["expiresAt"], expiry)


if __name__ == "__main__":
    unittest.main()
