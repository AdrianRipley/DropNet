# SPDX-License-Identifier: GPL-3.0-or-later
"""Print true when this workflow has already passed on exactly the files of the pushed commit.

A merge often holds the same files as the branch it brings in. Any doubt or error prints false, so the checks run.
"""
import json
import os
import subprocess
import sys


def command(*words):
    return subprocess.run(words, check=True, capture_output=True, text=True, timeout=60).stdout


def same_files(sha):
    """The commit and those of its parents that hold the same tree."""
    tree, *parents = command("git", "show", "-s", "--format=%T %P", sha).split()
    return [sha] + [p for p in parents if command("git", "show", "-s", "--format=%T", p).strip() == tree]


def passed(env, api):
    repository, main = env["GITHUB_REPOSITORY"], env["DEFAULT_BRANCH"]
    file = env["GITHUB_WORKFLOW_REF"].split("@")[0].rsplit("/", 1)[1]
    # Work branches may run a shorter set of checks. On the main branch that is not enough.
    need_full = env.get("SHORT_ON_BRANCHES") == "true" and env["GITHUB_REF"] == f"refs/heads/{main}"
    for sha in same_files(env["GITHUB_SHA"]):
        runs = api(f"repos/{repository}/actions/workflows/{file}/runs?head_sha={sha}&per_page=100")
        for run in runs["workflow_runs"]:
            # GitHub's own filter by result can miss a run that passed after a second attempt.
            if run["conclusion"] != "success":
                continue
            # A pull request is checked after joining it to its base: other files than those of its commit.
            if run["event"] not in ("push", "workflow_dispatch"):
                continue
            if need_full and run["event"] == "push" and run["head_branch"] != main:
                continue
            jobs = api(f"repos/{repository}/actions/runs/{run['id']}/jobs?per_page=100")
            # A run that skipped a job proves nothing about it. In a run that passed, a failed job is an advisory one.
            if jobs["total_count"] == len(jobs["jobs"]) and all(
                    job["conclusion"] in ("success", "failure") for job in jobs["jobs"]):
                return run["html_url"]
    return None


if __name__ == "__main__":
    try:
        found = passed(os.environ, lambda path: json.loads(command("gh", "api", path)))
        print(f"Already passed: {found}" if found else "These files have not passed yet", file=sys.stderr)
    except (KeyError, ValueError, OSError, subprocess.SubprocessError) as error:
        found = None
        print(f"Cannot tell, so the checks run: {error} {getattr(error, 'stderr', '') or ''}", file=sys.stderr)
    print("true" if found else "false")
