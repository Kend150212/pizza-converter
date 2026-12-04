#!/usr/bin/env python3
"""
Pizza Converter - AI SHORTS long-path fix tests (04/12/2026, Ken order
"tu dong sua lai ten neu bi dai qua").

Ken bug report 04/12/2026: AI SHORTS on the Nvidia Jensen Huang video
failed twice with FileNotFoundError for a highlight clip whose full path
was 284 chars (Windows MAX_PATH is 260; the PC has long paths off, so
ffmpeg could write the file but Python could never open it again).
The fix (ai_studio_worker.py): every generated highlight path is kept
<= 240 chars. Short names are unchanged; long ones drop the repeated
video stem from the clip file name and keep the AI summary title
(tag_label) as the identifier, truncating the tag only if still too
long. The user's source video is never renamed.

Hermetic: pure path-string functions only, no ffmpeg / network / files.
The ai_studio.rs wiring check reads the Rust source as text.
"""

import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
WORKER_DIR = os.path.join(PROJECT_ROOT, "src-tauri", "src")
for _p in (TESTS_DIR, PROJECT_ROOT, WORKER_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ai_studio_worker

OUT_DIR = r"C:\Users\Ken Dao\Downloads\Pizza-Converter"
NVIDIA_STEM = ("REPLAY's Nvidia CEO Jensen Huang testifies before US Congress "
               "- FRANCE 24 English [3tM_dub_vi (1)")
LAUREN_STEM = "Lauren Tan - SpaceXAI engineer [EWSUvEyFwjc]"


class TestHighlightPathsShortNamesUnchanged(unittest.TestCase):
    def test_short_stem_keeps_legacy_names(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, LAUREN_STEM)
        self.assertEqual(folder, os.path.join(OUT_DIR, LAUREN_STEM + "_AI_Highlights"))
        clip = ai_studio_worker.highlight_clip_path(folder, LAUREN_STEM, "No_One_Above_Law", 1)
        self.assertEqual(clip, os.path.join(
            folder, LAUREN_STEM + "_Highlight_01_No_One_Above_Law.mp4"))

    def test_short_tag_is_kept_verbatim(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, LAUREN_STEM)
        clip = ai_studio_worker.highlight_clip_path(folder, LAUREN_STEM, "Short", 2)
        self.assertTrue(clip.endswith("_Highlight_02_Short.mp4"))


class TestHighlightPathsLongStem(unittest.TestCase):
    def test_nvidia_video_paths_fit_max_path(self):
        # Exact failing case from the 04/12/2026 log: old code produced a
        # 284-char clip path; the fix must keep every path <= 240.
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, NVIDIA_STEM)
        self.assertLessEqual(len(folder), 240)
        for idx in (1, 2, 10):
            clip = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "No_One_Above_Law", idx)
            self.assertLessEqual(len(clip), 240, clip)
            self.assertLess(len(clip), 260, clip)

    def test_long_stem_drops_stem_keeps_ai_title_and_index(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, NVIDIA_STEM)
        clip = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "No_One_Above_Law", 1)
        self.assertTrue(clip.endswith("Highlight_01_No_One_Above_Law.mp4"), clip)
        # The clip FILE name no longer repeats the long video stem (the
        # folder name may still carry it - the folder fits on its own).
        self.assertNotIn("Nvidia", os.path.basename(clip))

    def test_long_stem_clips_are_unique_per_index(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, NVIDIA_STEM)
        names = {ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "Same_Tag", i)
                 for i in range(1, 11)}
        self.assertEqual(len(names), 10)

    def test_very_long_tag_is_truncated_to_fit(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, NVIDIA_STEM)
        long_tag = "A" * 120
        clip = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, long_tag, 1)
        self.assertLessEqual(len(clip), 240, clip)
        self.assertIn("Highlight_01_", clip)

    def test_deep_out_dir_shortens_folder_stem(self):
        deep = os.path.join(OUT_DIR, "A" * 60, "B" * 60)
        folder = ai_studio_worker.shorten_highlights_folder(deep, NVIDIA_STEM)
        self.assertLessEqual(len(folder), 240)
        clip = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "No_One_Above_Law", 1)
        self.assertLessEqual(len(clip), 240, clip)

    def test_120_char_stem_fits(self):
        stem = "X" * 120
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, stem)
        clip = ai_studio_worker.highlight_clip_path(folder, stem, "Some_Title_Here", 3)
        self.assertLessEqual(len(clip), 240, clip)
        self.assertLess(len(clip), 260, clip)

    def test_deterministic(self):
        folder = ai_studio_worker.shorten_highlights_folder(OUT_DIR, NVIDIA_STEM)
        a = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "No_One_Above_Law", 1)
        b = ai_studio_worker.highlight_clip_path(folder, NVIDIA_STEM, "No_One_Above_Law", 1)
        self.assertEqual(a, b)


class TestHighlightPathsWiring(unittest.TestCase):
    def test_worker_main_uses_shortening_helpers(self):
        with open(os.path.join(WORKER_DIR, "ai_studio_worker.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("shorten_highlights_folder(out_dir, stem)", src)
        self.assertIn("highlight_clip_path(shorts_dir, stem, tag_label, idx)", src)
        self.assertNotIn('os.path.join(shorts_dir, f"{stem}_Highlight_{idx:02d}_{tag_label}.mp4")', src)

    def test_rust_output_stem_guard_wired(self):
        with open(os.path.join(PROJECT_ROOT, "src-tauri", "src", "ai_studio.rs"), encoding="utf-8") as f:
            rs = f.read()
        self.assertIn("shorten_generated_stem(", rs)
        self.assertIn("fn shorten_generated_stem(", rs)


if __name__ == "__main__":
    unittest.main()
