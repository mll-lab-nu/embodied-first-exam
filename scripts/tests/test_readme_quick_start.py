"""Keep the paper's published counts independent of the checkout used for the quick start."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from task_conventions import readme_quick_start


class QuickStartCountsTest(unittest.TestCase):
    def test_paper_and_checkout_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = Path(tmp)
            for suite, mode in (("robodojo", "standard"), ("robodojo", "privileged"), ("humanclaw", "standard")):
                task = tasks / suite / f"{suite}-example-{mode}"
                task.mkdir(parents=True)
                (task / "task.toml").touch()
            text = readme_quick_start(tasks)

        self.assertIn("2,288 tests and 456 core tasks", text)
        self.assertIn("in 2 task dirs", text)


if __name__ == "__main__":
    unittest.main()
