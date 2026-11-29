import unittest
from sonar_scope import coverage_scope, normalize_js, verify_revision, validate_sha


class SonarScopeTest(unittest.TestCase):
    def test_js_paths_and_test_records(self):
        data = "TN:\nSF:auth.mjs\nDA:1,1\nend_of_record\nTN:\nSF:tests/auth.test.mjs\nDA:1,1\nend_of_record\n"
        report, paths = normalize_js(data, {"functions/auth.mjs", "functions/tests/auth.test.mjs"})
        self.assertEqual(paths, {"functions/auth.mjs"})
        self.assertEqual(report, "TN:\nSF:functions/auth.mjs\nDA:1,1\nend_of_record\n")

    def test_unknown_duplicate_and_traversal_rejected(self):
        for name in ("../auth.mjs", "/auth.mjs", "missing.mjs", "auth.mjs,other"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                normalize_js(f"SF:{name}\nend_of_record\n", {"functions/auth.mjs"})
        with self.assertRaises(ValueError):
            normalize_js("SF:auth.mjs\nend_of_record\n"*2, {"functions/auth.mjs"})

    def test_scope_exact(self):
        self.assertEqual(coverage_scope({"session_search/a.py","functions/a.mjs","README.md"},
            ["session_search/a.py"], ["session_search/a.py"], {"functions/a.mjs"}), "README.md")
        for xml in ([], ["session_search/a.py"]*2, ["session_search/other.py"]):
            with self.assertRaises(ValueError):
                coverage_scope({"session_search/a.py","functions/a.mjs"}, ["session_search/a.py"], xml, {"functions/a.mjs"})

    def test_revision_and_tree(self):
        verify_revision("merge", "merge", "tree", "tree")
        for args in (("other","merge","tree","tree"),("merge","merge","a","b")):
            with self.assertRaises(ValueError):
                verify_revision(*args)

    def test_git_revision_argument_cannot_be_an_option(self):
        self.assertEqual(validate_sha("a"*40), "a"*40)
        for value in ("--help", "HEAD", "a"*39, "a"*40+"^{tree}", "A"*40):
            with self.assertRaises(ValueError):
                validate_sha(value)
