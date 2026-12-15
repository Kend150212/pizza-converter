#!/usr/bin/env python3
"""
Pizza Converter — Comprehensive 4-Tier Test Runner
Executes Tiers 1-4 opaque-box tests covering all 23 features in PROJECT.md.
"""

import sys
import os
import unittest
import time
import json
import argparse
from datetime import datetime, timezone

# Ensure project root and tests/ are in path
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from test_tier1_features import TestTier1FeatureCoverage
from test_tier2_boundaries import TestTier2Boundaries
from test_tier3_interactions import TestTier3Interactions
from test_tier4_scenarios import TestTier4Scenarios
from test_cloud_only_dubbing import TestCloudOnlyDubbing
# 30/11/2026 — Tier 5 grew: Cloud-Only Dubbing + Dubbing Sync Fix + iQIYI Downloader.
from test_dubbing_sync import TestDetectOrigOnset, TestFitTempoForSlot, TestRenderStudioDubbingMixSync
from test_dubbing_iqiyi_fix import (
    TestTranslationRouting, TestGarbageTranslation, TestSplitLongDubSegments,
    TestDetectDubOnset, TestFitTempoZhVi, TestEvaluateDubSync,
    TestSlotOverflowGuard, TestDubScriptWiring,
)
from test_iqiyi_downloader import TestIqiyiDownloader
# 01/12/2026 — Dub SRT + JSON sidecars (Ken order: "Luu ca SRT + JSON").
from test_dub_sidecar import (
    TestBuildDubSrtText, TestParseSrtText, TestDubSidecarPaths,
    TestSaveLoadRoundTrip, TestLoadFallbacks, TestDubSidecarWiring,
)
# 01/12/2026 - Studio Voice tooltip + active voice name (Ken order).
from test_radial_studio_voice import TestRadialStudioVoice
# 04/12/2026 - AI SHORTS long-path auto-shorten (Ken order: "tu dong sua lai ten neu bi dai qua").
from test_ai_shorts_long_path import (
    TestHighlightPathsShortNamesUnchanged, TestHighlightPathsLongStem,
    TestHighlightPathsWiring,
)
# 06/12/2026 - Torrent/Magnet download via aria2c (Ken order: "Them torrent/magnet qua aria2c").
from test_torrent_downloader import (
    TestTorrentClassifyMirror, TestTorrentDisplayNameMirror,
    TestParseAria2cMirror, TestBuildAria2cArgsMirror,
    TestClassifyAria2cErrorMirror, TestTorrentRustWiring,
    TestTorrentFrontendWiring, TestTorrentQuickDownloadNode,
)
# 06/12/2026 - aria2c auto-download on first torrent use (Ken order: "tu tai khi dung lan dau").
# 06/12/2026 - One-click Auto Build (Ken order: "Lam luong tu dung 1 cu bam").
from test_auto_build import (
    TestSelectSegmentsForTarget, TestAutoPaceFactor, TestBuildAtempoChain,
    TestScaleWordTimestamps, TestParseAutoBuildTargetSecs, TestAutoBuildWiring,
)
from test_aria2c_autodownload import (
    TestAria2cReleaseConstantsMirror, TestAria2cVersionOkMirror,
    TestAria2cManagedBinMirror, TestAria2cAutodownloadRustWiring,
)
# 07/12/2026 - 1.0.8.14: Voice Local API removed + 5 audiogram templates + Smart Cut one-click (Ken order).
from test_10814 import (
    TestVoiceApiRemoved, TestAudiogramTemplatesWiring,
    TestAudiogramCanvasRenders, TestSmartCutOneClick,
)
# 07/12/2026 - 1.0.8.15: Fast render + 5 new audiogram templates with AI backgrounds (Ken order).
from test_10815 import (
    TestDetectBestH264Encoder, TestDetectCudaOverlay, TestBuildCudaBurnCmd,
    TestRenderSpeedWiring, TestAudiogramFourteenWiring, TestAudiogramAIRenders,
)
# 07/12/2026 - 1.0.8.16: Audiogram picker + LIVE DEMO show the AI photos (Ken order).
from test_10816 import (
    TestAudiogramPhotoCommand, TestAudiogramPhotoPicker, TestAudiogramPhotoFallback,
)
# 07/12/2026 - 1.0.8.17: lazy photo loader + LIVE DEMO fills panel + AI pill
# auto-shrinks with slice count (Ken orders 22:21 + 22:30 ET).
from test_10817 import (
    TestLazyAudiogramLoader, TestLiveDemoFillsPanel, TestRadialBadgeScale,
)
# 08/12/2026 - 1.0.8.18: embedded-script undefined names + render-speed wiring.
from test_10818 import (
    TestEmbeddedScriptUndefinedNames, TestRenderSpeedEncoderWiring,
)
# 08/12/2026 - 1.0.8.19: existing SRT auto-read for review + burn captions.
from test_10819 import (
    TestExistingSubtitleCandidates, TestLoadExistingSubtitles,
    TestExistingSubtitleWiring,
)
# 08/12/2026 - 1.0.9.1: Smart Cut English labels + closed-state Quick build panel.
from test_1091 import TestSmartCut1091
# 14/12/2026 - 1.0.9.2: login cookies (browser + cookies.txt) for Video Downloader.
from test_1092 import TestLoginCookies1092

def run_suite(tiers=None, verbose=False, json_output=False):
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()

    # Tier 5: feature-extension tests added after the 4-tier suite.
    tier5_suite = unittest.TestSuite()
    for _tc in (TestCloudOnlyDubbing, TestDetectOrigOnset, TestFitTempoForSlot,
                TestRenderStudioDubbingMixSync, TestIqiyiDownloader,
                TestTranslationRouting, TestGarbageTranslation,
                TestSplitLongDubSegments, TestDetectDubOnset, TestFitTempoZhVi,
                TestEvaluateDubSync, TestSlotOverflowGuard, TestDubScriptWiring,
                TestBuildDubSrtText, TestParseSrtText, TestDubSidecarPaths,
                TestSaveLoadRoundTrip, TestLoadFallbacks, TestDubSidecarWiring,
                TestRadialStudioVoice,
                TestHighlightPathsShortNamesUnchanged, TestHighlightPathsLongStem,
                TestHighlightPathsWiring,
                TestTorrentClassifyMirror, TestTorrentDisplayNameMirror,
                TestParseAria2cMirror, TestBuildAria2cArgsMirror,
                TestClassifyAria2cErrorMirror, TestTorrentRustWiring,
                TestTorrentFrontendWiring, TestTorrentQuickDownloadNode,
                TestAria2cReleaseConstantsMirror, TestAria2cVersionOkMirror,
                TestAria2cManagedBinMirror, TestAria2cAutodownloadRustWiring,
                TestSelectSegmentsForTarget, TestAutoPaceFactor, TestBuildAtempoChain,
                TestScaleWordTimestamps, TestParseAutoBuildTargetSecs, TestAutoBuildWiring,
                TestVoiceApiRemoved, TestAudiogramTemplatesWiring,
                TestAudiogramCanvasRenders, TestSmartCutOneClick,
                TestDetectBestH264Encoder, TestDetectCudaOverlay, TestBuildCudaBurnCmd,
                TestRenderSpeedWiring, TestAudiogramFourteenWiring, TestAudiogramAIRenders,
                TestAudiogramPhotoCommand, TestAudiogramPhotoPicker, TestAudiogramPhotoFallback,
                TestLazyAudiogramLoader, TestLiveDemoFillsPanel, TestRadialBadgeScale,
                TestEmbeddedScriptUndefinedNames, TestRenderSpeedEncoderWiring,
                TestExistingSubtitleCandidates, TestLoadExistingSubtitles,
                TestExistingSubtitleWiring, TestSmartCut1091,
                TestLoginCookies1092):
        tier5_suite.addTests(loader.loadTestsFromTestCase(_tc))

    tier_map = {
        1: ("Tier 1: Feature Coverage", loader.loadTestsFromTestCase(TestTier1FeatureCoverage)),
        2: ("Tier 2: Boundary & Corner Cases", loader.loadTestsFromTestCase(TestTier2Boundaries)),
        3: ("Tier 3: Cross-Feature Interactions", loader.loadTestsFromTestCase(TestTier3Interactions)),
        4: ("Tier 4: Real-World Scenarios", loader.loadTestsFromTestCase(TestTier4Scenarios)),
        5: ("Tier 5: Dubbing & Downloader Extensions", tier5_suite)
    }

    selected_tiers = tiers if tiers else [1, 2, 3, 4, 5]

    print("\n" + "=" * 70)
    print("  PIZZA CONVERTER — 4-TIER REQUIREMENT-DRIVEN E2E TEST RUNNER")
    print("=" * 70)
    print(f"Timestamp: {datetime.now(timezone.utc).isoformat()}")
    print(f"Target Directory: {PROJECT_ROOT}")
    print(f"Active Tiers: {selected_tiers}\n")

    overall_start = time.perf_counter()
    tier_results = []
    total_run = 0
    total_failures = 0
    total_errors = 0
    total_skipped = 0

    for tier_num in selected_tiers:
        tier_name, test_group = tier_map[tier_num]
        print(f"--> Running {tier_name} ({test_group.countTestCases()} test cases)...")

        runner = unittest.TextTestRunner(verbosity=2 if verbose else 1, stream=sys.stdout)
        start_time = time.perf_counter()
        result = runner.run(test_group)
        duration = time.perf_counter() - start_time

        t_run = result.testsRun
        t_fail = len(result.failures)
        t_err = len(result.errors)
        t_skip = len(result.skipped)

        total_run += t_run
        total_failures += t_fail
        total_errors += t_err
        total_skipped += t_skip

        tier_status = "PASS" if (t_fail == 0 and t_err == 0) else "FAIL"

        tier_results.append({
            "tier": tier_num,
            "name": tier_name,
            "status": tier_status,
            "run": t_run,
            "passed": t_run - t_fail - t_err,
            "failures": t_fail,
            "errors": t_err,
            "skipped": t_skip,
            "duration_sec": round(duration, 3),
            "failure_details": [
                {"test": str(f[0]), "trace": f[1]} for f in result.failures + result.errors
            ]
        })
        print(f"    Result: {tier_status} | Run: {t_run} | Passed: {t_run - t_fail - t_err} | Failures: {t_fail} | Errors: {t_err} | Time: {duration:.3f}s\n")

    total_duration = time.perf_counter() - overall_start
    overall_status = "PASSED" if (total_failures == 0 and total_errors == 0) else "FAILED"

    print("=" * 70)
    print("  TEST SUITE SUMMARY MATRIX")
    print("=" * 70)
    print(f"{'Tier':<35} | {'Status':<8} | {'Run':<6} | {'Passed':<6} | {'Failed':<6} | {'Time (s)':<8}")
    print("-" * 75)
    for r in tier_results:
        print(f"{r['name']:<35} | {r['status']:<8} | {r['run']:<6} | {r['passed']:<6} | {r['failures'] + r['errors']:<6} | {r['duration_sec']:<8.3f}")
    print("-" * 75)
    print(f"{'TOTAL / OVERALL':<35} | {overall_status:<8} | {total_run:<6} | {total_run - total_failures - total_errors:<6} | {total_failures + total_errors:<6} | {total_duration:<8.3f}")
    print("=" * 70 + "\n")

    report_data = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall_status,
        "total_run": total_run,
        "total_passed": total_run - total_failures - total_errors,
        "total_failures": total_failures,
        "total_errors": total_errors,
        "total_skipped": total_skipped,
        "total_duration_sec": round(total_duration, 3),
        "tiers": tier_results
    }

    report_path = os.path.join(TESTS_DIR, "test_results.json")
    try:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report_data, f, indent=2)
        print(f"Structured test report written to: {report_path}")
    except Exception as e:
        print(f"Warning: could not write test_results.json: {e}")

    return 0 if overall_status == "PASSED" else 1

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pizza Converter 4-Tier Test Runner")
    parser.add_argument("--tier", type=int, choices=[1, 2, 3, 4, 5], help="Run only specific tier (1, 2, 3, 4) or 5 = Cloud-Only Dubbing")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose test runner output")
    parser.add_argument("--json", action="store_true", help="Output summary in json")

    args = parser.parse_args()
    selected_tiers = [args.tier] if args.tier else None
    exit_code = run_suite(tiers=selected_tiers, verbose=args.verbose, json_output=args.json)
    sys.exit(exit_code)
