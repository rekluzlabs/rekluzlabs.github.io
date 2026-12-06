"""Safety regressions for the on-demand publisher rehearsal."""
import os
import re
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_maintenance import DOCS, NOW, ROOT, SCRIPT, TEMP_ROOT
from update import run

WORKFLOW = ROOT.parent / ".github/workflows/vaultcuisine-advisory-update.yml"
APPROVED = ("lifecycle", "compatibility", "pricing")


def job(workflow, name):
    return re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  \w+:\n|\Z)", workflow).group(1)


class RehearsalSafetyTests(unittest.TestCase):
    def test_dispatch_is_explicit_and_schedule_cannot_rehearse(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:\n    inputs:\n      rehearse_publication:", workflow)
        self.assertIn("type: boolean\n        required: false\n        default: false", workflow)
        rehearsal = job(workflow, "rehearsal")
        monitor = job(workflow, "monitor")
        publisher = job(workflow, "publish")
        self.assertIn("if: github.event_name == 'workflow_dispatch' && inputs.rehearse_publication == true", rehearsal)
        self.assertIn("github.ref == 'refs/heads/main'", rehearsal)
        self.assertIn("github.event_name == 'schedule' && vars.VC_ADVISORY_SCHEDULE_ENABLED == 'true'", monitor)
        self.assertIn("inputs.rehearse_publication != true", monitor)
        self.assertIn("!(github.event_name == 'workflow_dispatch' && inputs.rehearse_publication == true)", publisher)
        self.assertIn("vars.VC_ADVISORY_PUBLISH == 'true'", publisher)
        self.assertIn("vars.VC_LIVE_SYNC_VERIFIED == 'true'", publisher)

    def test_rehearsal_has_no_commit_or_push_capability(self):
        rehearsal = job(WORKFLOW.read_text(encoding="utf-8"), "rehearsal")
        self.assertIn("permissions:\n      contents: read", rehearsal)
        self.assertIn("persist-credentials: false", rehearsal)
        self.assertIn('cp -a "$GITHUB_WORKSPACE/." "$work/repo/"', rehearsal)
        self.assertIn("git remote remove origin", rehearsal)
        self.assertIn("update.py --output \"$work/report\" --publish", rehearsal)
        self.assertIn("python3 VaultCuisine-Advisories/scripts/check_paths.py", rehearsal)
        self.assertIn("git add -- VaultCuisine-Advisories/gemini-lifecycle.json VaultCuisine-Advisories/gemini-compatibility.json VaultCuisine-Advisories/gemini-pricing.json", rehearsal)
        self.assertIn("git diff --cached --binary", rehearsal)
        self.assertNotIn("contents: write", rehearsal)
        self.assertNotIn("git commit", rehearsal)
        self.assertNotIn("git push", rehearsal)
        self.assertNotIn("GITHUB_TOKEN", rehearsal)

    def test_real_path_checker_includes_staged_changes(self):
        with patch("subprocess.check_output", return_value="index.html\n") as git:
            with self.assertRaisesRegex(ValueError, "unexpected modified paths"):
                runpy.run_path(str(SCRIPT / "check_paths.py"), run_name="__main__")
        git.assert_called_once_with(["git", "diff", "HEAD", "--name-only"], text=True)

    def test_dry_run_cannot_publish_even_with_process_gates_set(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            root = Path(directory) / "VaultCuisine-Advisories"
            (root / "scripts").mkdir(parents=True)
            (root / "scripts" / "update.py").write_text("fixture", encoding="utf-8")
            for kind in APPROVED:
                (root / f"gemini-{kind}.json").write_bytes((ROOT / f"gemini-{kind}.json").read_bytes())
            prior = {kind: (root / f"gemini-{kind}.json").read_bytes() for kind in APPROVED}
            with patch.dict(os.environ, {"VC_ADVISORY_PUBLISH": "true", "VC_LIVE_SYNC_VERIFIED": "true"}):
                with patch.object(Path, "write_bytes", side_effect=AssertionError("dry run entered publication")):
                    run(root, Path(directory) / "report", DOCS, publish=False, today=NOW)
            self.assertEqual(prior, {kind: (root / f"gemini-{kind}.json").read_bytes() for kind in APPROVED})


if __name__ == "__main__":
    unittest.main()
