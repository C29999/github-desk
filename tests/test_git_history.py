import copy
import unittest

from git_history import GithubError, fetch_history, format_commit_time, layout_history


def commit(sha, parents=(), day=1, message=None):
    return {"sha": sha, "parents": [{"sha": p} for p in parents],
            "html_url": "https://github.com/example/project/commit/" + sha,
            "commit": {"message": message or "Commit " + sha,
                       "author": {"name": "Developer", "date": f"2026-12-{day:02d}T10:00:00Z"},
                       "committer": {"date": f"2026-12-{day:02d}T10:00:00Z"}}}


def branch(name, sha):
    return {"name": name, "commit": {"sha": sha}}


def sample():
    return [commit("f" * 40, ["e" * 40], 8, "Polish repository workspace"),
            commit("g" * 40, ["d" * 40], 7, "Explore another feature"),
            commit("e" * 40, ["b" * 40, "d" * 40], 6, "Merge feature/graph into main"),
            commit("d" * 40, ["c" * 40], 5, "Draw curved branch connections"),
            commit("b" * 40, ["a" * 40], 4, "Improve repository list"),
            commit("c" * 40, ["a" * 40], 3, "Add commit graph canvas"),
            commit("a" * 40, [], 1, "Initial commit")]


class LayoutTests(unittest.TestCase):
    def test_fork_merge_and_branch_heads(self):
        commits = sample()
        branches = [branch("feature/graph", "g" * 40), branch("main", "f" * 40)]
        graph = layout_history(commits, branches, "main")
        self.assertEqual(len(graph["ordered"]), 7)
        self.assertEqual(graph["positions"]["f" * 40]["lane"], 0)
        self.assertGreater(graph["lane_count"], 1)
        expected = {(c["sha"], p["sha"]) for c in commits for p in c["parents"]}
        self.assertEqual({(e["child"], e["parent"]) for e in graph["edges"]}, expected)
        for edge in graph["edges"]:
            self.assertFalse(edge["missing"])
            self.assertLess(graph["positions"][edge["child"]]["row"], graph["positions"][edge["parent"]]["row"])
            self.assertEqual(edge["lane"], graph["positions"][edge["parent"]]["lane"])

    def test_clock_skew_cannot_reverse_parent_relationship(self):
        graph = layout_history([commit("root", [], 8), commit("tip", ["root"], 1)], [branch("main", "tip")], "main")
        self.assertEqual([c["sha"] for c in graph["ordered"]], ["tip", "root"])

    def test_missing_parents_are_continuations_not_nodes(self):
        graph = layout_history([commit("merge", ["outside", "other"])], [branch("main", "merge")], "main")
        self.assertEqual(set(graph["positions"]), {"merge"})
        self.assertTrue(all(edge["missing"] for edge in graph["edges"]))
        self.assertEqual(len({edge["lane"] for edge in graph["edges"]}), 2)

    def test_disconnected_histories_stay_disconnected(self):
        graph = layout_history([commit("one"), commit("two")], [branch("main", "one"), branch("orphan", "two")], "main")
        self.assertEqual(graph["edges"], [])
        self.assertEqual(len(graph["positions"]), 2)

    def test_same_head_labels_and_duplicate_commits(self):
        graph = layout_history([commit("a"), commit("a")], [branch("topic", "a"), branch("main", "a")], "main")
        self.assertEqual(len(graph["ordered"]), 1)
        self.assertEqual(graph["labels"]["a"], ["main", "topic"])
        self.assertEqual(graph["lane_count"], 1)

    def test_octopus_merge_has_all_parents(self):
        graph = layout_history([commit("m", ["a", "b", "c"]), commit("a"), commit("b"), commit("c")], [branch("main", "m")], "main")
        self.assertEqual(len(graph["edges"]), 3)
        self.assertEqual(len({e["lane"] for e in graph["edges"]}), 3)

    def test_timestamp_converts_to_shanghai(self):
        self.assertEqual(format_commit_time(commit("a")), "2026-12-01 18:00")
        self.assertEqual(format_commit_time({}), "时间未知")

    def test_cycle_fails_explicitly(self):
        with self.assertRaises(ValueError):
            layout_history([commit("a", ["b"]), commit("b", ["a"])], [], "main")


class FakeClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get_page(self, path, params):
        self.calls.append((path, dict(params)))
        return self.handler(path, params)


class FetchTests(unittest.TestCase):
    def test_branch_pages_dedup_and_pinned_continuation(self):
        def handler(path, params):
            if path.endswith("/branches"):
                return ([branch("main", "head")] if params["page"] == 1 else [branch("same-tip", "head")], params["page"] == 1)
            self.assertEqual(params["sha"], "head")
            return ([commit("head", ["old"])], True) if params["page"] == 1 else ([commit("old")], False)
        client = FakeClient(handler)
        first = fetch_history(client, "owner/repo", "main")
        original = copy.deepcopy(first)
        self.assertEqual(len(client.calls), 3)  # two branch pages, one shared tip
        second = fetch_history(client, "owner/repo", "main", previous=first)
        self.assertEqual(len(client.calls), 4)
        self.assertEqual(first, original)
        self.assertEqual(len(second["commits"]), 2)
        self.assertEqual(second["next_pages"], {})
        self.assertFalse(any(e["missing"] for e in second["graph"]["edges"]))

    def test_single_branch_uses_that_head_and_retains_scope(self):
        def handler(path, params):
            if path.endswith("/branches"):
                return [branch("main", "m"), branch("feature/a", "f")], False
            self.assertEqual(params["sha"], "f")
            return [commit("f")], params["page"] == 1
        client = FakeClient(handler)
        first = fetch_history(client, "owner/repo", "main", "feature/a")
        second = fetch_history(client, "owner/repo", "main", previous=first)
        self.assertEqual(second["selected_branch"], "feature/a")
        self.assertEqual(second["refs"], {"feature/a": "f"})

    def test_failed_pagination_preserves_snapshot(self):
        first_client = FakeClient(lambda path, params: ([branch("main", "h")], False) if path.endswith("/branches") else ([commit("h", ["p"])], True))
        first = fetch_history(first_client, "owner/repo", "main")
        original = copy.deepcopy(first)
        def fail(path, params):
            raise GithubError(403, "rate limit")
        with self.assertRaises(GithubError):
            fetch_history(FakeClient(fail), "owner/repo", "main", previous=first)
        self.assertEqual(first, original)

    def test_empty_repository(self):
        result = fetch_history(FakeClient(lambda path, params: ([], False)), "owner/empty", "main")
        self.assertEqual(result["commits"], [])
        self.assertEqual(result["next_pages"], {})

    def test_deleted_selected_branch_reports_error(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            fetch_history(FakeClient(lambda p, a: ([branch("main", "h")], False)), "owner/repo", "main", "deleted")

    def test_shared_ancestors_are_not_duplicated(self):
        def handler(path, params):
            if path.endswith("/branches"):
                return [branch("main", "m"), branch("topic", "t")], False
            return [commit(params["sha"], ["root"]), commit("root")], False
        result = fetch_history(FakeClient(handler), "owner/repo", "main")
        self.assertEqual(len(result["commits"]), 3)


if __name__ == "__main__":
    unittest.main()
