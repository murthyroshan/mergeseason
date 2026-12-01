"""A small GitHub GraphQL client.

It uses the GITHUB_TOKEN environment variable when set (the daily job), and
otherwise the GitHub CLI's own login (`gh api graphql`) for local runs. The token
is never printed or written to disk by this code.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

ENDPOINT = "https://api.github.com/graphql"
USER_AGENT = "mergeseason (open-source study of first pull requests)"


class GitHubError(RuntimeError):
    pass


class NotFound(GitHubError):
    pass


class Client:
    def __init__(self, pause: float = 0.0, retries: int = 6):
        self.token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self.pause = pause
        self.retries = retries
        self.calls = 0

    def query(self, query: str, retries: int | None = None) -> dict:
        """Run one query and return its `data`. Retries on errors, waiting longer each time."""
        last = "no attempt made"
        for attempt in range(retries or self.retries):
            if self.pause:
                time.sleep(self.pause)
            self.calls += 1
            try:
                body = self._post(query) if self.token else self._cli(query)
            except urllib.error.HTTPError as err:
                # 403 and 429 are how GitHub says "slow down" on a direct call.
                last = f"HTTP {err.code}" + (" secondary rate limit" if err.code in (403, 429) else "")
            except (urllib.error.URLError, subprocess.SubprocessError, OSError, http.client.HTTPException, ValueError) as err:
                last = f"{type(err).__name__}: {err}"
            else:
                data = body.get("data")
                errors = body.get("errors")
                if data is not None and not errors:
                    return data
                # A partial answer is not accepted: a missing value must never look like zero.
                last = json.dumps(errors or body)[:300]
                if errors and all(e.get("type") == "NOT_FOUND" for e in errors):
                    raise NotFound(last)  # the repository or account does not exist: retrying cannot help
            # GitHub's short-term limit asks callers to wait a few minutes, far longer than an ordinary retry.
            slow_down = "secondary rate limit" in last.lower() or "abuse" in last.lower()
            time.sleep(120 * (attempt + 1) if slow_down else 3 + 5 * attempt)
        raise GitHubError(last)

    def _post(self, query: str) -> dict:
        req = urllib.request.Request(
            ENDPOINT,
            data=json.dumps({"query": query}).encode(),
            headers={"Authorization": f"bearer {self.token}", "User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)

    def _cli(self, query: str) -> dict:
        done = subprocess.run(
            ["gh", "api", "graphql", "-f", "query=" + query],
            capture_output=True, text=True, encoding="utf-8", timeout=90,
        )
        try:
            return json.loads(done.stdout)
        except json.JSONDecodeError as err:
            raise OSError(done.stderr.strip()[:300] or "gh returned no JSON") from err
