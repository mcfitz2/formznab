"""Tests for the NZBGet extension."""

import importlib.util
import pathlib
import tempfile
import unittest

PATH = pathlib.Path(__file__).parent.parent / "nzbget" / "F1Rename" / "main.py"
spec = importlib.util.spec_from_file_location("f1rename", PATH)
f1rename = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f1rename)


class PlannedRenamesTest(unittest.TestCase):
    def plan(self, job, *names):
        with tempfile.TemporaryDirectory() as d:
            for name in names:
                (pathlib.Path(d) / name).touch()
            return [pathlib.Path(dst).name for _, dst in f1rename.planned_renames(job, d)]

    def test_prefixes_the_video_only(self):
        job = "Formula 1 S2026E76 Formula1.2026.Spanish.Grand.Prix"
        self.assertEqual(self.plan(job, "a.mkv", "a.nfo"), ["Formula 1 S2026E76 a.mkv"])

    def test_leaves_numbered_files_and_other_jobs_alone(self):
        self.assertEqual(self.plan("Formula 1 S2026E76 x", "Formula1.S2026E76.mkv"), [])
        self.assertEqual(self.plan("Survivor.S50E01", "a.mkv"), [])


if __name__ == "__main__":
    unittest.main()
