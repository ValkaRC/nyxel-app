"""Runs the layers and writes one report.

Layers are separate on purpose: a unit failure should not need a device, and an
adversarial failure should be readable without reading the other 130 checks.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Modules that cannot be exercised offline, with the reason, so the coverage
# gate stays honest instead of being lowered for everyone.
COVERAGE_EXEMPT = {
    "aphone/device.py": "needs a real phone over adb",
    "aphone/setup.py": "downloads 1.3 GB of model and runtime; covered by a separate install test",
    "aphone/hardware.py": "the probe is tested live, but the install half downloads the model and runtime",
    "aphone/backends/windows.py": "the PywinautoDriver half needs Windows; the double covers the rest",
    "aphone/voice.py": "the DPAPI and SAPI paths need Windows",
    "aphone/lab/runner.py": "the lab measuring itself would count its own bookkeeping",
    "aphone/lab/layers.py": "the lab measuring itself",
    "aphone/lab/coverage.py": "the lab measuring itself; the tracer only runs inside it",
}

UNTESTABLE = [
    "Windows accessibility driver (pywinauto/UIA): no Windows machine here; the double stands in for it",
    "schtasks registration: the command is built and tested, the registration itself needs Windows",
    "DPAPI encryption: the call is guarded and tested to refuse off Windows, the real key needs Windows",
    "Windows Arabic voices (SAPI): which voices his machine has is only knowable from the probe",
    "PyInstaller Windows build: the spec builds and runs on Linux, the Windows exe is unbuilt",
    "Typing into a real window: the three mechanisms (keys, the control's value, the clipboard) are "
    "covered by a driver double; which one works on a real desktop is only knowable from a selftest zip",
    "The foreground program's build name on Windows (process image, size, mtime): the pure part is "
    "tested, the Win32 call has never run on a desktop",
    "The Android helper's app version: the field is documented and parsed by a test, the phone that "
    "sends it is not here",
    "Real screen-read cost on a phone: every perceive number in this report comes from a simulated tree "
    "on a desktop",
]


@dataclass
class LayerResult:
    name: str
    checks: int = 0
    failures: list[str] = field(default_factory=list)
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return max(0, self.checks - len(self.failures))

    @property
    def ok(self) -> bool:
        return not self.failures


@dataclass
class LabReport:
    layers: list[LayerResult] = field(default_factory=list)
    performance: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    started: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return all(l.ok for l in self.layers)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "started": self.started,
            "seconds": round(self.seconds, 2),
            "layers": [{"name": l.name, "checks": l.checks, "passed": l.passed,
                        "failed": len(l.failures), "failures": l.failures,
                        "seconds": round(l.seconds, 2), "notes": l.notes} for l in self.layers],
            "performance": self.performance,
            "coverage": self.coverage,
            "untestable": UNTESTABLE,
        }


# ------------------------------------------------------------------- existing
def _suite():
    from tests import run_tests as T
    return T


UNIT_TESTS = ["test_safety", "test_hardware_tiers", "test_installer_assets", "test_voice",
              "test_recipes", "test_files", "test_jobs", "test_securelog_and_report", "test_link",
              "test_planner_and_goals", "test_hardware_paths_and_schema",
              "test_lockscreen", "test_matching", "test_ui_renders", "test_spatial", "test_corrections", "test_corrections_scope",
              "test_intent", "test_retrieval",
              "test_dialog_detection", "test_apps_registry", "test_launcher_and_open", "test_showcase_page", "test_textutil_and_coverage_keys", "test_ui_engine_and_the_microphone_button", "test_engine_runs_a_sentence_and_reports_every_step", "test_the_base_model_is_found_wherever_it_shipped", "test_the_three_voice_states_each_say_their_own_words", "test_one_wheel_and_one_wav_folder", "test_closing_matches_the_process_and_never_a_title", "test_two_identical_elements_stop_the_replay_instead_of_picking_one", "test_the_microphone_records_listens_and_hands_the_sentence_on", "test_a_new_voice_is_a_file_copy", "test_the_recogniser_can_be_swapped_for_a_general_one", "test_a_lock_a_close_and_a_write_each_end_in_a_question", "test_the_microphone_source_records_a_wav_without_a_microphone", "test_doctor_names_one_file", "test_system_actions", "test_schema_surface", "test_save_dialog_is_found_by_its_class", "test_save_dialog_that_will_not_take_the_path", "test_plan_preview", "test_plan_preview_and_learning", "test_listening", "test_state_graph_and_search", "test_app_map_version_gate", "test_typing_lands_or_says_so", "test_self_curriculum", "test_screen_context", "test_edge_selectors", "test_gate_in_the_search", "test_risk_gate", "test_selftest_translation", "test_overnight_lab", "test_history_store", "test_app_cards", "test_prediction_error", "test_attribution", "test_edge_testimony", "test_aci_gate", "test_night_budgets", "test_certificate", "test_history_query", "test_cheap_verify_and_local_replan", "test_words_in_the_sentence", "test_witness_in_the_loop", "test_no_silent_success", "test_stuck_loop_stops", "test_microphone_path", "test_tree_pruning", "test_perceive_budget", "test_prune_does_not_say_it_twice", "test_phone_helper_contract", "test_phone_helper_drives_the_agent", "test_doctor_reports_the_phone_helper", "test_console_is_utf8_before_any_output", "test_tree_readers", "test_rollback_on_a_failed_step", "test_market_bundles", "test_bridge", "test_dataset", "test_agent_chain", "test_teach", "test_cli_commands",
              # the answer path and the frozen build's two stand-ins
              "test_the_two_way_answer", "test_the_answer_to_the_ask", "test_the_window_asks_in_every_mode",
              "test_the_answer_model_runs_on_numpy",
              "test_the_recogniser_does_not_need_the_decoder_or_the_hub",
              # the launchers, the installer question, the voice out, the no-planner proof
              "test_the_launchers_never_install_by_themselves",
              "test_the_console_speaks_ascii",
              "test_the_live_microphone_ends_on_silence_and_lifts_a_quiet_voice",
              "test_the_endpointer_cuts_on_silence_and_keeps_the_words",
              "test_the_installer_asks_with_the_size_first",
              "test_the_window_speaks_before_it_listens",
              "test_the_no_planner_proof_and_the_window_launcher_agree",
              "test_the_voice_model_is_found_where_the_sheet_puts_it",
              "test_a_broken_microphone_keeps_the_question_open",
              "test_every_proof_command_has_its_own_function",
              "test_the_capture_path_names_the_microphone_and_never_blames_him",
              "test_the_voice_path_lifts_a_click_and_never_shows_a_traceback",
              "test_the_microphone_list_and_the_junk_guard",
              "test_the_stream_keeps_the_five_seconds_it_heard"]
INTEGRATION_TESTS = ["test_windows_tree_mapping", "test_windows_executor_paths",
                     "test_windows_full_agent", "test_android_still_works", "test_linkserver",
                     "test_link_bridge_socket", "test_chain_through_agent", "test_phone_client_over_socket", "test_search_on_a_device",
                     "test_integration_paths"]


def _run_suite_tests(names: list[str], layer: str) -> LayerResult:
    """Run named suite functions, counting the individual checks they make."""
    T = _suite()
    res = LayerResult(name=layer)
    t0 = time.time()
    real_check = T.check
    for name in names:
        before = len(T.FAILS)
        counted = [0]

        def counting_check(n, cond, detail="", _c=counted, _r=real_check):
            _c[0] += 1
            return _r(n, cond, detail)

        T.check = counting_check
        try:
            getattr(T, name)()
        except Exception:
            res.failures.append(f"{name}: crashed\n{traceback.format_exc()[-800:]}")
            counted[0] += 1
        finally:
            T.check = real_check
        res.checks += max(1, counted[0])
        for f in T.FAILS[before:]:
            res.failures.append(f"{name}: {f}")
    res.seconds = time.time() - t0
    return res


def write_report(report: "LabReport", out_dir: str) -> tuple[str, str]:
    """One human report and one machine report, side by side."""
    os.makedirs(out_dir, exist_ok=True)
    md = os.path.join(out_dir, "lab-report.md")
    js = os.path.join(out_dir, "lab-report.json")
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(report.to_dict(), fh, ensure_ascii=False, indent=2)
    lines = ["# aphone lab", "",
             f"overall: {'PASS' if report.ok else 'FAIL'}  ·  {report.seconds:.1f}s  ·  started {report.started}",
             "", "| layer | checks | passed | failed | seconds |", "|---|---|---|---|---|"]
    for l in report.layers:
        lines.append(f"| {l.name} | {l.checks} | {l.passed} | {len(l.failures)} | {l.seconds:.1f} |")
    for l in report.layers:
        if l.failures:
            lines += ["", f"## {l.name} failures", ""]
            lines += [f"- {f}" for f in l.failures]
        if l.notes:
            lines += ["", f"## {l.name} notes", ""] + [f"- {n}" for n in l.notes]
    if report.performance:
        lines += ["", "## performance", ""] + [f"- {k}: {v}" for k, v in report.performance.items()]
    if report.coverage:
        lines += ["", "## coverage per module", "", "| module | lines | covered | % |", "|---|---|---|---|"]
        for mod, c in report.coverage.items():
            lines.append(f"| {mod} | {c['total']} | {c['covered']} | {c['pct']} |")
        low = [m for m, c in report.coverage.items() if c["pct"] < 50]
        lines += ["", "under 50%: " + (", ".join(low) if low else "none")]
        lines += ["", "## exempt, with the reason", ""]
        lines += [f"- {m}: {why}" for m, why in COVERAGE_EXEMPT.items()]
    lines += ["", "## not testable on this machine", ""] + [f"- {u}" for u in UNTESTABLE]
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return md, js


def run_all(layers: list[str] | None = None, with_coverage: bool = True) -> "LabReport":
    from . import layers as L
    from .coverage import measure
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    t0 = time.time()
    wanted = layers or ["unit", "integration", "regression", "adversarial", "robustness", "performance"]
    order = [("unit", run_unit), ("integration", run_integration),
             ("regression", L.run_regression), ("adversarial", L.run_adversarial),
             ("robustness", L.run_robustness), ("performance", L.run_performance)]
    report = LabReport(started=started)
    for name, fn in order:
        if name not in wanted:
            continue
        try:
            report.layers.append(fn())
        except Exception:
            lr = LayerResult(name=name)
            lr.checks = 1
            lr.failures.append(f"layer crashed\n{traceback.format_exc()[-1200:]}")
            report.layers.append(lr)
    perf = next((l for l in report.layers if l.name == "performance"), None)
    if perf:
        report.performance = {"notes": perf.notes}
    if with_coverage:
        try:
            report.coverage = measure(lambda: run_all(
                ["unit", "integration", "regression", "adversarial", "robustness"],
                with_coverage=False))
        except Exception:
            report.coverage = {}
        # the rule, enforced: a module nobody tests is a module nobody can trust
        thin = {m: c for m, c in report.coverage.items()
                if c["pct"] < 30 and m.replace("\\", "/") not in COVERAGE_EXEMPT}
        if thin:
            gate = LayerResult(name="coverage", checks=1,
                               failures=[f"{m} is only {c['pct']}% covered ({c['covered']}/{c['total']} lines)"
                                         for m, c in thin.items()])
            report.layers.append(gate)
        else:
            report.layers.append(LayerResult(name="coverage", checks=1))
    report.seconds = time.time() - t0
    return report


def run_unit() -> LayerResult:
    return _run_suite_tests(UNIT_TESTS, "unit")


def run_integration() -> LayerResult:
    return _run_suite_tests(INTEGRATION_TESTS, "integration")
