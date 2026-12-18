"""The 1214 gate must pin positive, complete and unskipped CPU collections."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import check_attention_1214 as gate


class AttentionGateTest(unittest.TestCase):
    def test_manifest_covers_both_protocols_and_the_patched_package(self):
        expected = gate.cases()
        self.assertEqual(len(expected["package"]), 105)
        self.assertEqual(len(expected["protocol"]), 16)
        self.assertEqual(len(expected["scheduler"]), 17)
        self.assertTrue(all("test_tp4_bounded_prefill::" in case for case in expected["scheduler"]))
        for group in ("consume", "profile", "request", "identity", "rows", "state"):
            self.assertTrue(any(f"_steering_{group}::" in name for name in expected["package"]))

    def test_reject_incomplete_or_inconsistent_junit(self):
        cases = ["module::test_a", "module::test_b"]

        def check(names, extra="", **counts):
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "report.xml"
                attrs = " ".join(f'{key}="{value}"' for key, value in counts.items())
                content = "".join(
                    f'<testcase classname="module" name="test_{name}">{extra}</testcase>'
                    for name in names
                )
                path.write_text(f'<testsuite tests="{len(names)}" {attrs}>{content}</testsuite>')
                return gate.verify(path, cases)

        self.assertEqual(check("ba"), 2)
        for names in ("", "a", "aa", "ac", "abc"):
            with self.subTest(names=names), self.assertRaises(ValueError):
                check(names)
        for field, outcome in (("skipped", "skipped"), ("failures", "failure"), ("errors", "error")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                check("ab", **{field: 1})
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                check("ab", f"<{outcome}/>")


if __name__ == "__main__":
    unittest.main()
