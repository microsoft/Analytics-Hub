#!/usr/bin/env python3
"""
Nightly traffic snapshot for the Analytics Hub.

Pulls two sources and appends to docs/data/traffic-history.json:

  1. GitHub Traffic API for every repo listed in REPOS (views, clones,
     referrers, popular paths, plus public meta: stars/forks/watchers).
     Requires a PAT with `repo` scope in env var GITHUB_TOKEN. Push access
     is required per-repo to read traffic endpoints; repos the token can't
     reach fall back to public meta only.

  2. Microsoft Clarity Data Export API for every project in CLARITY_SITES
     (sessions, pages-per-session, scroll depth, engagement time over the
     last 1 day). Requires CLARITY_API_TOKEN in env. Cap is 10 calls/day
     per Clarity project.

Idempotent: re-running on the same UTC date overwrites that day's snapshot
rather than appending a duplicate.

Standard library only — no pip installs needed in the workflow.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib import error, request

# ---------------------------------------------------------------- config

REPOS: list[str] = [
    "microsoft/Analytics-Hub",
    "microsoft/DecodingSuperUsage",
    "microsoft/superuserimpact",
    "microsoft/customizecopilot",
    "microsoft/AI-in-One-Dashboard",
    "microsoft/CopilotChatAnalytics",
    "microsoft/GitHubCopilotImpact",
    "microsoft/What-I-Did-Copilot",
    "microsoft/M365UsageAnalytics",
    "microsoft/PAX",
    "microsoft/PAX-Cookbook",
    "microsoft/CreditUsage",
    "microsoft/What-I-did-with-Cowork",
    "microsoft/CoworkDashboard",
    "microsoft/CoworkSuperUser",
    "microsoft/DataHub-App-for-Microsoft-Copilot-Agents-Cowork-and-Autopilots",
    "microsoft/ValueLens-for-Microsoft-Copilot",
    "microsoft/ConsumptionCentral-for-Microsoft-Copilot",
    "microsoft/AgentEvaluator-for-Copilot-Studio",
    "microsoft/AI-Solutions-Intelligence-Dashboard",
    "microsoft/ESS",
    "microsoft/Personal-Dashboard",
    "olivierpecheux/copilot-adoption-sentiment-report",
    "jordankingisalive/CopilotROICalculator",
]

# Repos where the TRAFFIC_PAT is KNOWN to lack push access. The script will
# log their 403/404 responses but NOT fail the run. Every other repo in REPOS
# is treated as a hard dependency: any non-200 response from its traffic
# endpoints causes the script to exit non-zero so GitHub Actions emails a
# failure notification. This is what catches silent PAT expiry / revocation.
EXPECTED_FORBIDDEN: frozenset[str] = frozenset({
    "olivierpecheux/copilot-adoption-sentiment-report",
    # Read-only collaborator on this repo — traffic API needs push access.
    # Remove this entry once write access is granted.
    "microsoft/What-I-did-with-Cowork",
    # Traffic API returns 403 "Must have push access" as of 2026-08-28.
    # Repo metadata (stars, releases) still collects on read access.
    # Remove this entry once write access is granted.
    "microsoft/AgentEvaluator-for-Copilot-Studio",
    # Added to REPOS on 2026-09-17. The org token is a fine-grained PAT scoped
    # to selected repositories, so a newly-created repo is not covered until it
    # is picked at the next weekly rotation. Listed here so the nightly run does
    # not go red every night in the meantime, which would bury a real PAT expiry.
    # Remove this entry once a rotation includes it - the run log shows whether
    # its traffic call returned 200.
    "microsoft/CoworkDashboard",
})

# Maximum allowed age (in hours) of any required repo's lastTrafficSync at the
# end of a successful run. Daily cron + 14-day rolling API window means a fresh
# sync should land every 24h; we allow a 12h safety buffer.
MAX_SYNC_AGE_HOURS: int = 36

# Immutability window — daily buckets (dailyViews / dailyClones) older than
# this are frozen and never overwritten. GitHub's Traffic API finalises
# counts within ~48h; we allow a small buffer. This protects the audit
# trail against silent revisions from the API on already-recorded days.
IMMUTABILITY_WINDOW_DAYS: int = 3

# Minimum URLs expected in the Clarity per-URL snapshot for a healthy site.
# Below this we assume the URL dimension call returned an empty / degenerate
# response (Clarity outage, token scope regression, dim rename, etc.) and
# fail loud so the audit page never renders green-on-empty.
#
# Thresholds are per-site: a busy multi-page hub returning 4 URLs is a real
# signal, whereas a low-traffic personal homepage can legitimately see only a
# couple of distinct URLs on a quiet day.
MIN_URLS_PER_SNAPSHOT: int = 5
MIN_URLS_PER_SITE: dict[str, int] = {
    "analytics-hub": 5,
}

# Clarity Data Export API tokens are scoped per-project: the token alone
# determines which project's data the call returns. We keep one entry per
# project so we know what to label the snapshot in the output JSON.
#
# Each entry: label -> (project_id_for_display, env_var_name_holding_token)
CLARITY_SITES: dict[str, tuple[str, str]] = {
    "analytics-hub": ("wxb0r23ozh", "CLARITY_TOKEN_HUB"),
}

OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "data" / "traffic-history.json"

# Default token — the microsoft-org-scoped fine-grained PAT. Rotates weekly
# because Microsoft's SAML SSO policy caps PAT lifetime at 8 days.
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

# Personal token — scoped to jordankingisalive/* repos. Not subject to the
# microsoft-org 8-day cap, so it can be a long-lived PAT.
GITHUB_TOKEN_PERSONAL = os.environ.get("GITHUB_TOKEN_PERSONAL", "").strip()

# Owners routed to the personal token. Anything else uses GITHUB_TOKEN.
_PERSONAL_TOKEN_OWNERS: frozenset[str] = frozenset({"jordankingisalive"})


def _token_for_repo(repo: str) -> str:
    """Return the appropriate PAT for a given owner/repo."""
    owner = repo.split("/", 1)[0]
    if owner in _PERSONAL_TOKEN_OWNERS and GITHUB_TOKEN_PERSONAL:
        return GITHUB_TOKEN_PERSONAL
    return GITHUB_TOKEN

# ---------------------------------------------------------------- helpers


def _get_json(
    url: str, headers: dict[str, str], response_headers: dict[str, str] | None = None,
) -> tuple[int, dict | list | None]:
    """Return (status, parsed_json_or_None). Never raises for HTTP errors."""
    req = request.Request(url, headers=headers, method="GET")
    try:
        with request.urlopen(req, timeout=30) as resp:
            if response_headers is not None:
                expiry = resp.headers.get("github-authentication-token-expiration")
                if expiry:
                    response_headers["tokenExpiry"] = expiry
            body = resp.read().decode("utf-8")
            return resp.status, (json.loads(body) if body else None)
    except error.HTTPError as e:
        return e.code, None
    except (error.URLError, TimeoutError, json.JSONDecodeError) as e:
        print(f"  ! network/parse error for {url}: {e}", file=sys.stderr)
        return 0, None


# ---------------------------------------------------------------- github


def gh_headers(repo: str) -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "analytics-hub-snapshot",
    }
    token = _token_for_repo(repo)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def fetch_repo_meta(repo: str) -> dict | None:
    status, data = _get_json(f"https://api.github.com/repos/{repo}", gh_headers(repo))
    if status != 200 or not isinstance(data, dict):
        print(f"  ! meta {repo}: HTTP {status}", file=sys.stderr)
        return None
    return {
        "stars": data.get("stargazers_count"),
        "forks": data.get("forks_count"),
        "watchers": data.get("subscribers_count"),
        "openIssues": data.get("open_issues_count"),
        "pushedAt": data.get("pushed_at"),
        "defaultBranch": data.get("default_branch"),
    }


def fetch_releases(repo: str) -> dict | None:
    """Release asset download counts.

    Unlike the traffic endpoints this needs only read access, so it works for
    every repo including ones we cannot pull traffic for. GitHub reports a
    cumulative lifetime count per asset rather than a time series, so the daily
    snapshot is what turns it into a trend: storing today's total lets the
    dashboard difference consecutive days into "downloads since yesterday".

    Returns None when the repo has no releases, so the caller can leave the key
    absent rather than writing a misleading zero.
    """
    status, data = _get_json(
        f"https://api.github.com/repos/{repo}/releases?per_page=100", gh_headers(repo)
    )
    if status != 200 or not isinstance(data, list) or not data:
        if status not in (200, 404):
            print(f"  ! releases {repo}: HTTP {status}", file=sys.stderr)
        return None

    assets: list[dict] = []
    total = 0
    for rel in data:
        for a in (rel.get("assets") or []):
            count = a.get("download_count") or 0
            total += count
            assets.append({
                "name": a.get("name"),
                "downloads": count,
                "release": rel.get("tag_name"),
                "publishedAt": rel.get("published_at"),
                "size": a.get("size"),
            })
    if not assets:
        return None
    assets.sort(key=lambda x: x["downloads"], reverse=True)
    return {
        "totalDownloads": total,
        "assetCount": len(assets),
        "releaseCount": len(data),
        "assets": assets[:25],
    }


def fetch_traffic(repo: str) -> tuple[dict, list[tuple[str, int]]]:
    """Fetch all 4 traffic endpoints.

    Returns (data_dict, failures) where failures is a list of
    (endpoint_key, http_status) tuples for any non-200 response. The caller
    decides whether the failures are expected (EXPECTED_FORBIDDEN) or hard
    errors that must abort the run.
    """
    out: dict = {}
    failures: list[tuple[str, int]] = []
    headers = gh_headers(repo)

    for key, path in (
        ("views", "traffic/views"),
        ("clones", "traffic/clones"),
        ("referrers", "traffic/popular/referrers"),
        ("paths", "traffic/popular/paths"),
    ):
        url = f"https://api.github.com/repos/{repo}/{path}"
        if repo == "microsoft/Analytics-Hub" and key == "views":
            response_headers: dict[str, str] = {}
            status, data = _get_json(url, headers, response_headers)
            expires_at = None
            if response_headers.get("tokenExpiry"):
                try:
                    expires_at = datetime.strptime(
                        response_headers["tokenExpiry"], "%Y-%m-%d %H:%M:%S UTC",
                    ).replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
                except ValueError:
                    print("  ! token expiry header has an unsupported date format", file=sys.stderr)
            out["tokenStatus"] = {
                "expiresAt": expires_at,
                "checkedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "apiStatus": status,
            }
        else:
            status, data = _get_json(url, headers)
        if status == 200 and data is not None:
            out[key] = data
        else:
            failures.append((key, status))
            if status in (403, 404):
                print(f"  - {repo}/{key}: HTTP {status} (no push access — skipping)", file=sys.stderr)
            else:
                print(f"  ! {repo}/{key}: HTTP {status}", file=sys.stderr)
    return out, failures


# ---------------------------------------------------------------- clarity


def fetch_clarity(
    token: str, by_url: bool = False, num_days: int = 3
) -> dict | None:
    """Single Clarity Data Export call. num_days=3 is the maximum allowed.

    The token is project-scoped — Clarity returns data for whichever
    project generated it. No project ID is sent on the request.

    numOfDays=3 is the maximum supported by the free Clarity Data Export
    API and matches the default 3-day rolling window shown in the Clarity
    dashboard UI. Each daily snapshot therefore covers the trailing 3
    days; consumers should treat the latest snapshot as a 3-day rolling
    summary, not a single-day total.

    num_days=1 is also accepted, and is what makes arbitrary windows
    possible. Three-day snapshots taken daily overlap by two days, so they
    cannot be summed - every calendar day sits inside three of them, and
    adding seven of them inflates the total roughly threefold. A 1-day
    call returns a single non-overlapping day, so any span (7, 14, 30)
    becomes a straight sum. Stored separately under dailySnapshots; the
    3-day series is left alone because the 100+ days already collected
    cannot be re-derived at 1-day resolution.

    When by_url=True, adds ``dimension1=URL`` so metrics are broken out
    per page URL instead of aggregated site-wide. This is what powers the
    per-page ranking view (which sub-app is winning, etc.).
    """
    if not token:
        return None
    params = f"numOfDays={int(num_days)}"
    if by_url:
        params += "&dimension1=URL"
    url = (
        "https://www.clarity.ms/export-data/api/v1/project-live-insights"
        f"?{params}"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "analytics-hub-snapshot",
    }
    status, data = _get_json(url, headers)
    if status == 200:
        return data
    label = f"{num_days}-day by-url" if by_url else f"{num_days}-day"
    print(f"  ! clarity ({label}): HTTP {status}", file=sys.stderr)
    return None


def clarity_traffic_corrupt(data) -> str | None:
    """Return a reason string when a Clarity payload is physically impossible,
    else None.

    Clarity's Traffic metric reports totalSessionCount (all sessions, bots
    included) and totalBotSessionCount. A capture where bots exceed the total
    cannot be real - it means that export was partial or mismatched (seen on the
    daily series' first run, 2026-09-18: 778 bots vs 557 total). Storing it would
    inject negative "human" sessions and phantom bots into every summed window
    that includes it, which is exactly what flattened a 3d->7d step while the
    clean 3-day rolling series scaled normally. Reject such payloads at write
    time so a single bad capture can never reach the file.
    """
    if not isinstance(data, list):
        return None
    for group in data:
        if (group or {}).get("metricName") != "Traffic":
            continue
        info = group.get("information") or []
        if not info:
            return None
        row = info[0] or {}
        try:
            tot = int(row.get("totalSessionCount"))
            bot = int(row.get("totalBotSessionCount"))
        except (TypeError, ValueError):
            return None
        if bot > tot:
            return f"totalBotSessionCount={bot} > totalSessionCount={tot}"
        return None
    return None


# ---------------------------------------------------------------- main


def main() -> int:
    now = datetime.now(timezone.utc)
    today_key = now.strftime("%Y-%m-%d")

    # Load existing history (or start fresh).
    if OUTPUT.exists():
        try:
            history = json.loads(OUTPUT.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"! corrupt history file, starting over: {OUTPUT}", file=sys.stderr)
            history = {}
    else:
        history = {}
    history.setdefault("repos", {})
    history.setdefault("sites", {})

    if not GITHUB_TOKEN:
        print("! GITHUB_TOKEN not set — public meta only, no traffic data", file=sys.stderr)
    if not GITHUB_TOKEN_PERSONAL:
        print(
            "! GITHUB_TOKEN_PERSONAL not set — jordankingisalive/* repos "
            "will fall back to GITHUB_TOKEN (likely 403 without it)",
            file=sys.stderr,
        )

    # Per-repo health: maps repo -> list[(endpoint, http_status)] of non-200s.
    repo_failures: dict[str, list[tuple[str, int]]] = {}
    # Clarity captures rejected at write time for being physically impossible
    # (bots > total sessions). Collected here and raised as a health gate below.
    clarity_corrupt: list[str] = []

    # --- GitHub ---
    for repo in REPOS:
        print(f"github: {repo}")
        entry = history["repos"].setdefault(repo, {})
        # Long-memory daily series, keyed by YYYY-MM-DD. Each run's API
        # response covers up to 14 days; we merge new days in and let
        # newer values overwrite the same date if seen twice.
        daily_views  = entry.setdefault("dailyViews", {})
        daily_clones = entry.setdefault("dailyClones", {})

        meta = fetch_repo_meta(repo)
        if meta:
            entry["meta"] = meta

        # Release downloads. Deliberately outside the traffic block: it needs
        # only read access, so it still works for repos where traffic 403s.
        releases = fetch_releases(repo)
        if releases:
            entry["releases"] = releases
            # Cumulative totals are useless as a trend on their own, so keep a
            # daily series of the running total. Differencing consecutive days
            # is what turns it into "downloads on this day".
            dl_daily = entry.setdefault("dailyDownloads", {})
            dl_daily[today_key] = releases["totalDownloads"]

        traffic, failures = fetch_traffic(repo)
        token_status = traffic.pop("tokenStatus", None)
        if repo == "microsoft/Analytics-Hub" and token_status is not None:
            if token_status["apiStatus"] != 200:
                token_status["expiresAt"] = history.get("trafficToken", {}).get("expiresAt")
            history["trafficToken"] = token_status
        if failures:
            repo_failures[repo] = failures
        if traffic:
            today_date_iso = now.date()
            for bucket in (traffic.get("views",  {}) or {}).get("views",  []):
                day = (bucket.get("timestamp") or "")[:10]
                if not day:
                    continue
                # Freeze days older than IMMUTABILITY_WINDOW_DAYS to keep
                # the audit trail stable against late GitHub revisions.
                if day in daily_views:
                    try:
                        day_date = datetime.strptime(day, "%Y-%m-%d").date()
                        if (today_date_iso - day_date).days > IMMUTABILITY_WINDOW_DAYS:
                            continue
                    except ValueError:
                        pass
                daily_views[day] = {
                    "count":   bucket.get("count", 0),
                    "uniques": bucket.get("uniques", 0),
                }
            for bucket in (traffic.get("clones", {}) or {}).get("clones", []):
                day = (bucket.get("timestamp") or "")[:10]
                if not day:
                    continue
                if day in daily_clones:
                    try:
                        day_date = datetime.strptime(day, "%Y-%m-%d").date()
                        if (today_date_iso - day_date).days > IMMUTABILITY_WINDOW_DAYS:
                            continue
                    except ValueError:
                        pass
                daily_clones[day] = {
                    "count":   bucket.get("count", 0),
                    "uniques": bucket.get("uniques", 0),
                }
            # Referrers and paths are snapshot-in-time, not time series.
            # Keep only the latest.
            if "referrers" in traffic:
                entry["referrers"] = traffic["referrers"]
            if "paths" in traffic:
                entry["paths"] = traffic["paths"]
            entry["lastTrafficSync"] = today_key

        # Drop the legacy `snapshots` key if it's still hanging around
        # from the prior data shape.
        entry.pop("snapshots", None)

    # --- Clarity ---
    for label, (project_id, env_var) in CLARITY_SITES.items():
        token = os.environ.get(env_var, "").strip()
        if not token:
            print(f"! {env_var} not set — skipping {label}", file=sys.stderr)
            continue
        print(f"clarity: {label} ({project_id or 'no id'})")
        site = history["sites"].setdefault(
            label, {"projectId": project_id, "snapshots": {}}
        )
        if project_id:
            site["projectId"] = project_id
        # Aggregate metrics (existing behaviour — whole-site totals)
        data = fetch_clarity(token)
        if data is not None:
            reason = clarity_traffic_corrupt(data)
            if reason:
                print(f"  ! clarity ({label}) 3-day snapshot rejected: {reason}",
                      file=sys.stderr)
                clarity_corrupt.append(
                    f"clarity[{label}].snapshots[{today_key}]: {reason}")
            else:
                site.setdefault("snapshots", {})[today_key] = data
        # Per-URL breakdown (new) — stored under a separate key so any
        # existing consumers of `snapshots` keep working. Costs one extra
        # Clarity API call per site per day; the free tier allows 10/day.
        data_by_url = fetch_clarity(token, by_url=True)
        if data_by_url is not None:
            site.setdefault("snapshotsByUrl", {})[today_key] = data_by_url
        # Single-day totals. These do NOT overlap, so consumers can sum any
        # number of them to get an exact 7-, 14- or 30-day figure - which the
        # 3-day series above can never give, because its windows overlap.
        # Third Clarity call per project per day; the free tier
        # allows 10. Deliberately NOT covered by a health gate yet: until a
        # run or two proves it, a hiccup here must not turn the nightly red
        # and bury a real PAT expiry.
        data_1d = fetch_clarity(token, num_days=1)
        if data_1d is not None:
            reason = clarity_traffic_corrupt(data_1d)
            if reason:
                print(f"  ! clarity ({label}) 1-day snapshot rejected: {reason}",
                      file=sys.stderr)
                clarity_corrupt.append(
                    f"clarity[{label}].dailySnapshots[{today_key}]: {reason}")
            else:
                site.setdefault("dailySnapshots", {})[today_key] = data_1d
        # One- and two-day URL blocks fill the remainder of 7/14-day app
        # windows without overlapping older 3-day blocks. Five calls/day total.
        for span, series_key in [(1, "dailySnapshotsByUrl"), (2, "twoDaySnapshotsByUrl")]:
            url_data = fetch_clarity(token, by_url=True, num_days=span)
            if isinstance(url_data, list) and any(
                group.get("metricName") == "Traffic"
                and isinstance(group.get("information"), list)
                for group in url_data if isinstance(group, dict)
            ):
                site.setdefault(series_key, {})[today_key] = url_data
            else:
                clarity_corrupt.append(f"clarity[{label}].{series_key}[{today_key}]: missing Traffic export")

    history["lastUpdated"] = now.isoformat().replace("+00:00", "Z")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {OUTPUT}")

    # ---------------- health gates (fail the workflow on regressions) ----
    # The script ALWAYS writes the file first so partial progress is
    # preserved, then exits non-zero if any health gate trips. A non-zero
    # exit fails the GitHub Actions run, which sends the repo's default
    # failure notification email.
    hard_errors: list[str] = []

    # Gate 1: any non-200 from a required repo's traffic endpoints.
    # Catches PAT expiry/revocation, GitHub outages, repo renames, and
    # accidental loss of push access. Known-forbidden repos are exempt.
    for repo, fails in repo_failures.items():
        if repo in EXPECTED_FORBIDDEN:
            continue
        codes = ", ".join(f"{k}={s}" for k, s in fails)
        hard_errors.append(f"{repo} traffic API failures: {codes}")

    # Gate 2: lastTrafficSync staleness. If a required repo hasn't had a
    # successful traffic sync within MAX_SYNC_AGE_HOURS, fail — even if
    # today's call ostensibly returned 200. Defends against partial
    # silent failures where the API responds 200 with empty payloads.
    today_date = now.date()
    for repo in REPOS:
        if repo in EXPECTED_FORBIDDEN:
            continue
        sync_str = (history["repos"].get(repo, {}) or {}).get("lastTrafficSync")
        if not sync_str:
            hard_errors.append(f"{repo}: lastTrafficSync missing")
            continue
        try:
            sync_date = datetime.strptime(sync_str, "%Y-%m-%d").date()
        except ValueError:
            hard_errors.append(f"{repo}: lastTrafficSync unparseable ({sync_str!r})")
            continue
        age_hours = (today_date - sync_date).days * 24
        if age_hours > MAX_SYNC_AGE_HOURS:
            hard_errors.append(
                f"{repo}: lastTrafficSync {sync_str} is {age_hours}h old "
                f"(> {MAX_SYNC_AGE_HOURS}h threshold)"
            )

    # Gate 3: Clarity per-URL canary. When snapshotsByUrl[today] exists
    # but has fewer than MIN_URLS_PER_SNAPSHOT unique URLs, treat that as
    # a silent failure (empty payload, dim rename, token scope regression).
    # Only checks sites where we ran a Clarity call this run — sites
    # skipped because the token env var was unset are not evaluated.
    for site_label in CLARITY_SITES:
        site_data = history["sites"].get(site_label) or {}
        by_url_map = site_data.get("snapshotsByUrl") or {}
        today_entry = by_url_map.get(today_key)
        if today_entry is None:
            # No per-URL call ran (token missing, or by-url fetch failed).
            # The Clarity token failure will already have been printed as
            # a warning above; we don't double-count as a hard error here.
            continue
        unique_urls: set[str] = set()
        for metric_group in today_entry:
            for row in (metric_group.get("information") or []):
                u = row.get("Url")
                if u:
                    unique_urls.add(u)
        threshold = MIN_URLS_PER_SITE.get(site_label, MIN_URLS_PER_SNAPSHOT)
        if len(unique_urls) < threshold:
            hard_errors.append(
                f"clarity[{site_label}].snapshotsByUrl[{today_key}]: only "
                f"{len(unique_urls)} unique URL(s) — expected ≥ {threshold}. "
                f"Possible causes: Clarity token expired, URL dimension renamed, "
                f"or a Clarity outage."
            )

    # Gate 4: corrupt Clarity captures. A payload where bots exceed total
    # sessions is physically impossible and was already refused storage above;
    # surface it so the run goes red and someone checks the Clarity export.
    # Unlike a missing daily call, this only fires on data we actually received
    # and proved impossible, so it can't mask a token/PAT expiry.
    hard_errors.extend(clarity_corrupt)

    if hard_errors:
        print("\n" + "=" * 60, file=sys.stderr)
        print("SNAPSHOT HEALTH FAILED — stakeholders depend on this data:", file=sys.stderr)
        for err in hard_errors:
            print(f"  × {err}", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        print(
            "Common causes: TRAFFIC_PAT expired or revoked; lost push "
            "access on a repo; GitHub API outage. Rotate the PAT in "
            "repo Settings → Secrets → Actions → TRAFFIC_PAT.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
