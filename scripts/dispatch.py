#!/usr/bin/env python3
"""Dispatch the server SDK battery and propagate the exact run's conclusion."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import validation_result

REPOSITORY = "rudderlabs/rudder-sdk-e2e-tests"
WORKFLOW = "server-sdk-validation.yml"
API = f"https://api.github.com/repos/{REPOSITORY}"


class GitHubAPIError(RuntimeError):
    def __init__(self, status):
        super().__init__(f"GitHub API request failed: HTTP {status}")
        self.status = status


def request(path, token, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
               "X-GitHub-Api-Version": "2026-03-10", "Content-Type": "application/json"}
    try:
        with urlopen(Request(API + path, body, headers), timeout=30) as response:
            content = response.read()
            return json.loads(content) if content else {}
    except HTTPError as error:
        # Never print an API response that could include credentials or inputs.
        code = error.code
        error.close()
        raise GitHubAPIError(code) from None
    except (URLError, TimeoutError, ConnectionError):
        raise RuntimeError("GitHub API request failed: transport error") from None


def inputs(environment):
    repository = environment["GITHUB_REPOSITORY"]
    suite = environment.get("SDK_E2E_SUITE", "full")
    # The central runner owns the SDK allowlist and candidate authorization.
    if not re.fullmatch(r"rudderlabs/[A-Za-z0-9_.-]+", repository):
        raise ValueError("the caller must be a rudderlabs repository")
    if suite != "full":
        raise ValueError("SDK_E2E_SUITE must be full; local harness checks are not exposed")
    run_id, attempt = environment["GITHUB_RUN_ID"], environment["GITHUB_RUN_ATTEMPT"]
    if not run_id.isdigit() or not attempt.isdigit():
        raise ValueError("invalid caller run identity")

    pr = environment.get("SDK_E2E_PR_NUMBER", "")
    merge_sha = environment.get("SDK_E2E_MERGE_SHA", "")
    if bool(pr) != bool(merge_sha):
        raise ValueError("pr-number and merge-sha must be supplied together")
    if pr:
        if not re.fullmatch(r"[1-9][0-9]*", pr):
            raise ValueError("pr-number must be a positive decimal PR number")
        if not re.fullmatch(r"[0-9a-f]{40}", merge_sha):
            raise ValueError("merge-sha must be a full lowercase commit SHA")
        sha = merge_sha
    else:
        sha = environment["GITHUB_SHA"]
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("GITHUB_SHA must be a full lowercase commit SHA")

    lane = environment.get("SDK_E2E_LANE", "current")
    version = environment.get("SDK_E2E_PACKAGE_VERSION", "")
    major = environment.get("SDK_E2E_MAJOR", "")
    if lane not in ("current", "next", "previous"):
        raise ValueError("lane must be current, next or previous")
    if major and not re.fullmatch(r"[1-9][0-9]*", major):
        raise ValueError("sdk-major must be a positive major number")
    if lane == "previous" and not major and not version:
        raise ValueError("previous source candidates require sdk-major")
    if lane == "next" and (repository != "rudderlabs/analytics-go" or version):
        raise ValueError("next requires a Go source candidate")

    baseline = environment.get("SDK_E2E_BASELINE_SHA", "")
    if baseline:
        if (repository != "rudderlabs/analytics-go" or lane != "current" or pr or version
                or environment.get("GITHUB_EVENT_NAME") != "pull_request"
                or environment.get("GITHUB_BASE_REF") != "v5.0.0"
                or not re.fullmatch(r"[0-9a-f]{40}", baseline)):
            raise ValueError("baseline-sha requires a Go v5 comparison")
        with open(environment["GITHUB_EVENT_PATH"], encoding="utf-8") as event_file:
            event = json.load(event_file)
        if (event.get("action") != "labeled" or event.get("label", {}).get("name") != "run-sdk-e2e"
                or event["pull_request"]["head"]["repo"]["full_name"] != repository):
            raise ValueError("baseline-sha requires a labeled same-repository PR")
        # Only the comparison baseline is a branch commit. The next candidate
        # must still pass the central merge-ref and freshness checks.
        sha = baseline

    correlation = f"{repository.split('/')[1]}-{run_id}-{attempt}-{sha}"
    selected = {"selection": "auto", "source_repository": repository, "source_sha": sha,
                "suite": suite, "request_id": correlation}
    if lane != "current":
        selected["lane"] = lane
        selected["request_id"] += f"-{lane}"
    if version:
        if not re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
            raise ValueError("package-version must be an exact stable version (X.Y.Z or vX.Y.Z)")
        if (environment.get("GITHUB_EVENT_NAME", "").startswith("pull_request")
                or environment.get("GITHUB_REF", "").startswith("refs/pull/")
                or pr or merge_sha):
            raise ValueError("published-package validation cannot originate from a pull request")
        if lane == "previous" and not major:
            major = version.removeprefix("v").split(".")[0]
        if major and version.removeprefix("v").split(".")[0] != major:
            raise ValueError("package-version does not match sdk-major")
        selected["package_version"] = version
        selected["request_id"] += f"-published-{version}"
    if environment.get("GITHUB_EVENT_NAME") == "pull_request":
        match = re.fullmatch(r"refs/pull/([1-9][0-9]*)/merge", environment.get("GITHUB_REF", ""))
        if not match:
            raise ValueError("pull_request validation requires a PR merge ref")
        if pr and (pr != match[1] or sha != environment.get("GITHUB_SHA")):
            raise ValueError("explicit PR candidate conflicts with the pull_request merge ref or SHA")
        base = environment.get("GITHUB_BASE_REF", "")
        if lane == "previous" and base != f"main-v{major}":
            raise ValueError("maintenance PR base does not match sdk-major")
        if lane != "previous" and base.startswith("main-v"):
            raise ValueError("maintenance PRs require the previous lane")
        if not baseline:
            selected["source_pr"] = match[1]
    elif pr:
        if environment.get("GITHUB_EVENT_NAME") == "pull_request_target":
            event_path = environment.get("GITHUB_EVENT_PATH")
            if not event_path:
                raise ValueError("pull_request_target validation requires an event payload")
            with open(event_path, encoding="utf-8") as event_file:
                event = json.load(event_file)
            if (not isinstance(event, dict) or type(event.get("number")) is not int
                    or event["number"] != int(pr)):
                raise ValueError("explicit PR candidate conflicts with the pull_request_target event PR number")
        selected["source_pr"] = pr
    if major:
        selected["sdk_major"] = major
    selected["request_id"] = selected["request_id"].replace(".", "_")
    return selected


def validate_run(run, run_id, correlation, allow_pending_title=False):
    if (run.get("id") != run_id or run.get("repository", {}).get("full_name") != REPOSITORY
            or run.get("event") != "workflow_dispatch" or run.get("head_branch") != "main"
            or run.get("path") != f".github/workflows/{WORKFLOW}"):
        raise RuntimeError("central run identity does not match this dispatch")
    if run.get("display_title") != f"sdk-e2e {correlation}":
        # GitHub initially returns the workflow name before expanding run-name.
        if (allow_pending_title and run.get("display_title") == "Server SDK validation"
                and run.get("status") in ("queued", "in_progress", "waiting", "pending", "requested")):
            return False
        raise RuntimeError("central run request title does not match this dispatch")
    return True


def dispatch_and_wait(token, selected, timeout=3000, poll=15):
    started = time.monotonic()
    dispatched = request(f"/actions/workflows/{WORKFLOW}/dispatches", token,
                         {"ref": "main", "inputs": selected})
    run_id = dispatched.get("workflow_run_id")
    if type(run_id) is not int or run_id <= 0:
        raise RuntimeError("dispatch did not return a workflow_run_id; refusing to guess a matching run")
    url = f"https://github.com/{REPOSITORY}/actions/runs/{run_id}"
    print(f"Server SDK validation: {url}", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"run-id={run_id}\nrun-url={url}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(f"[Server SDK validation]({url})\n\nCommit: `{selected['source_sha']}`\n")
            summary.write(f"\nLane: `{selected.get('lane', 'current')}`\n")
            if selected.get("package_version"):
                summary.write(f"\nMode: published package `{selected['package_version']}`\n")
    # A newly dispatched run can briefly return 404 before the first successful GET.
    initial_lookup_retries = 2
    while time.monotonic() - started < timeout:
        try:
            run = request(f"/actions/runs/{run_id}", token)
        except GitHubAPIError as error:
            if error.status != 404 or initial_lookup_retries == 0:
                raise
            initial_lookup_retries -= 1
            time.sleep(min(poll, max(0, timeout - (time.monotonic() - started))))
            continue
        initial_lookup_retries = 0
        verified = validate_run(run, run_id, selected["request_id"],
                                allow_pending_title=time.monotonic() - started < 30)
        if verified and run.get("status") == "completed":
            if run.get("conclusion") != "success":
                raise RuntimeError(f"server SDK validation concluded {run.get('conclusion')}; see {url}")
            report, package = validation_result.verified(token, run, selected, request, API)
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                    output.write(f"report={json.dumps(report, separators=(',', ':'))}\nvalidated-sha={report['commit']}\n")
                    if package:
                        output.write(f"package-file={package}\n")
            return url
        time.sleep(min(poll, max(0, timeout - (time.monotonic() - started))))
    raise RuntimeError(f"timed out waiting for server SDK validation; central run may still be active: {url}")


def main():
    try:
        token = os.environ.get("GH_TOKEN")
        if not token:
            raise ValueError("the token input is required for dispatch and polling")
        timeout = os.environ.get("SDK_E2E_TIMEOUT_SECONDS", "3000")
        if not re.fullmatch(r"[1-9][0-9]{0,3}", timeout) or int(timeout) > 3000:
            raise ValueError("timeout-seconds must be an integer from 1 to 3000")
        dispatch_and_wait(token, inputs(os.environ), timeout=int(timeout))
        return 0
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        print(f"Server SDK validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
