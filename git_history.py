"""GitHub commit history and graph layout, independent of the desktop widgets."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import heapq
from urllib.parse import quote

import requests

API = "https://api.github.com"
DISPLAY_TZ = timezone(timedelta(hours=8))
PAGE_SIZE = 50


def commit_datetime(commit):
    value = (commit.get("commit", {}).get("committer") or {}).get("date")
    value = value or (commit.get("commit", {}).get("author") or {}).get("date")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(DISPLAY_TZ)
    except (AttributeError, TypeError, ValueError):
        return None


def format_commit_time(commit):
    date = commit_datetime(commit)
    return date.strftime("%Y-%m-%d %H:%M") if date else "时间未知"


def author_name(commit):
    return ((commit.get("commit", {}).get("author") or {}).get("name")
            or (commit.get("author") or {}).get("login") or "Unknown")


def commit_parents(commit):
    return list(dict.fromkeys(p["sha"] for p in commit.get("parents", []) if p.get("sha")))


def layout_history(commits, branches, default_branch):
    """Children precede parents even when the commit clocks are out of order.

    Each pending parent owns a lane until visited. Missing parents retain their
    lanes too: they are continuation edges, never fabricated roots or commits.
    """
    by_sha = {c["sha"]: c for c in commits}
    incoming = Counter()
    for commit in by_sha.values():
        for parent in commit_parents(commit):
            if parent in by_sha:
                incoming[parent] += 1
    labels = {}
    for branch in sorted(branches, key=lambda b: (b["name"] != default_branch, b["name"])):
        labels.setdefault(branch["commit"]["sha"], []).append(branch["name"])

    def priority(sha):
        date = commit_datetime(by_sha[sha])
        return (-(date.timestamp() if date else 0), sha)

    ready = [priority(sha) for sha in by_sha if not incoming[sha]]
    heapq.heapify(ready)
    ordered = []
    while ready:
        _, sha = heapq.heappop(ready)
        ordered.append(sha)
        for parent in commit_parents(by_sha[sha]):
            if parent in by_sha:
                incoming[parent] -= 1
                if not incoming[parent]:
                    heapq.heappush(ready, priority(parent))
    if len(ordered) != len(by_sha):
        raise ValueError("提交关系中存在循环，无法绘制分支图")

    lanes = []
    positions = {}
    edges = []
    max_lanes = 1

    def allocate(sha, preferred=None):
        if sha in lanes:
            return lanes.index(sha)
        if preferred is not None and lanes[preferred] is None:
            lane = preferred
        elif None in lanes:
            lane = lanes.index(None)
        else:
            lane = len(lanes)
            lanes.append(None)
        lanes[lane] = sha
        return lane

    # Reserve visible branch tips first so the default branch starts at the left.
    for branch in sorted(branches, key=lambda b: (b["name"] != default_branch, b["name"])):
        sha = branch["commit"]["sha"]
        if sha in by_sha:
            allocate(sha)
    max_lanes = max(max_lanes, len(lanes))
    for row, sha in enumerate(ordered):
        lane = allocate(sha)
        positions[sha] = {"row": row, "lane": lane}
        lanes[lane] = None
        for index, parent in enumerate(commit_parents(by_sha[sha])):
            parent_lane = allocate(parent, lane if index == 0 else None)
            edges.append({"child": sha, "parent": parent, "lane": parent_lane,
                          "missing": parent not in by_sha})
        max_lanes = max(max_lanes, len(lanes))
    return {"ordered": [by_sha[sha] for sha in ordered], "positions": positions,
            "edges": edges, "labels": labels, "lane_count": max_lanes}


class GithubError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(f"HTTP {status}: {message}")


class GithubClient:
    def __init__(self, token, cancelled=lambda: False):
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}",
                                     "Accept": "application/vnd.github+json",
                                     "X-GitHub-Api-Version": "2022-11-28"})
        self.cancelled = cancelled

    def check_cancelled(self):
        if self.cancelled():
            raise InterruptedError("请求已取消")

    def get_page(self, path, params=None):
        # Retry only read requests. Writes in the manager are never replayed.
        for attempt in range(2):
            self.check_cancelled()
            try:
                response = self.session.get(API + path, params=params, timeout=(8, 20))
            except (requests.Timeout, requests.ConnectionError):
                self.check_cancelled()
                if attempt == 0:
                    continue
                raise ConnectionError("无法连接 GitHub，请检查网络后重试") from None
            self.check_cancelled()
            if response.status_code in (502, 503, 504) and attempt == 0:
                continue
            break
        if not response.ok:
            try:
                message = response.json().get("message", "请求失败")
            except ValueError:
                message = "GitHub 返回了无效响应"
            if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
                message = "GitHub API 额度已用完，请稍后刷新"
            raise GithubError(response.status_code, message)
        try:
            data = response.json()
        except ValueError:
            raise ValueError("GitHub 返回了无效响应，请稍后刷新") from None
        return data, "next" in response.links

    def close(self):
        self.session.close()


def fetch_history(client, full_name, default_branch, selected_branch=None, previous=None):
    """Load one page per selected branch, pinned to its recorded head SHA.

    Continuations do not move the branch tip or mutate a previous snapshot, so
    concurrent pushes and failed requests cannot skip or destroy loaded rows.
    """
    base = "/repos/" + "/".join(quote(part, safe="") for part in full_name.split("/"))
    if previous is None:
        branches = []
        page = 1
        while True:
            batch, more = client.get_page(base + "/branches", {"per_page": 100, "page": page})
            branches.extend(batch)
            if not more:
                break
            page += 1
        selected = [b for b in branches if not selected_branch or b["name"] == selected_branch]
        if selected_branch and not selected:
            raise ValueError("该分支已不存在，请刷新分支列表")
        refs = {b["name"]: b["commit"]["sha"] for b in selected}
        pages = {name: 1 for name in refs}
        by_sha = {}
    else:
        branches = previous["branches"]
        selected_branch = previous["selected_branch"]
        refs = dict(previous["refs"])
        pages = dict(previous["next_pages"])
        by_sha = {c["sha"]: c for c in previous["commits"]}

    next_pages = {}
    # Identical branch heads share a request while keeping all branch labels.
    cache = {}
    for name, page in pages.items():
        key = (refs[name], page)
        if key not in cache:
            try:
                cache[key] = client.get_page(base + "/commits", {
                    "sha": refs[name], "per_page": PAGE_SIZE, "page": page})
            except GithubError as exc:
                if exc.status == 409 and not by_sha:
                    cache[key] = ([], False)
                else:
                    raise
        batch, more = cache[key]
        by_sha.update({c["sha"]: c for c in batch})
        if more:
            next_pages[name] = page + 1
    commits = list(by_sha.values())
    return {"commits": commits, "branches": branches, "refs": refs,
            "next_pages": next_pages, "selected_branch": selected_branch,
            "graph": layout_history(commits, branches, default_branch)}
