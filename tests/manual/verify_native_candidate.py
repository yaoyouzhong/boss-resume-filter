"""Exercise the source GUI import/review/export/reopen flow with isolated samples.

Run with a real display (Linux may use Xvfb). This is not native EXE/DMG acceptance.
All app modules/configuration are copied into a fresh temporary directory first.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
JOB = "演示｜Python 后端工程师"


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def wait_for(root, predicate, errors, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if errors:
            raise AssertionError(errors)
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("GUI operation timed out")


def main():
    for name in ("DATA_MIGRATION", "GUARD_PERSISTENCE", "STARTUP_UPDATE"):
        os.environ[f"BOSS_RESUME_FILTER_DISABLE_{name}"] = "1"
    with tempfile.TemporaryDirectory(prefix="boss-native-candidate-") as directory:
        sandbox = Path(directory)
        # Copy source and public templates only, never runtime state or credentials.
        for source in ROOT.glob("*.py"):
            shutil.copy2(source, sandbox / source.name)
        for name in ("ui_config.json", "selectors.json", "CHANGELOG.md"):
            shutil.copy2(ROOT / name, sandbox / name)
        config = {"job_requirements": {JOB: {
            "job_uuid": "c368c3b9-e03e-4c20-ae5b-d47fd97bce50",
            "edu": "不限", "min_exp": 3,
            "keywords": [{"name": "Python", "weight": 2},
                         {"name": "SQL", "weight": 1},
                         {"name": "Docker", "weight": 1}],
        }}}
        (sandbox / "job_config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        (sandbox / "api_config.json").write_text('{"api_provider":"","model":"","base_url":""}', encoding="utf-8")
        samples = []
        for name in ("林样例", "陈样例", "周样例"):
            source = ROOT / "docs/assets/user-guide" / f"{name}-简历.txt"
            target = sandbox / source.name
            shutil.copy2(source, target)
            samples.append(str(target))
        sys.path.insert(0, str(sandbox))
        import gui_main
        import gui_external_import_dialog as dialog
        from storage import load_candidates_all
        from openpyxl import load_workbook

        errors = []
        root = tk.Tk()
        root.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
        with (
            patch.object(gui_main.BossFilterGUI, "_start_browser_auto_check"),
            patch.object(gui_main.BossFilterGUI, "_schedule_api_key_resolution"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("Network forbidden")),
        ):
            def new_app():
                return gui_main.BossFilterGUI(
                    root, education_api_config_path=sandbox / "api_config.json",
                    education_api_key_getter=lambda *_: "",
                    run_preferences_path=sandbox / "preferences.json",
                )

            app = new_app()
            app.show_page_result()
            original_show = dialog.show_external_import_dialog
            opened = []

            def show(*args, **kwargs):
                widget = original_show(*args, **kwargs)
                opened.append(widget)
                return widget

            def batch():
                with patch.object(dialog, "show_external_import_dialog", side_effect=show):
                    app.import_external_candidate()
                widget = opened[-1]
                browse = next(w for w in descendants(widget.window)
                              if w.winfo_class() == "TButton" and str(w.cget("text")) == "浏览…")
                with patch.object(dialog.filedialog, "askopenfilenames", return_value=tuple(samples)):
                    browse.invoke()
                widget.ai_enhance_var.set(False)
                widget.ai_resume_eval_var.set(False)
                widget.channel_var.set("其他")
                wait_for(root, lambda: widget.confirm_button.instate(["!disabled"]), errors)
                widget.confirm_button.invoke()
                wait_for(root, lambda: bool(widget.summary_var.get()) and widget.cancel_button.instate(["!disabled"]), errors)
                return widget

            widget = batch()
            records = load_candidates_all(sandbox / "candidates_all.json")
            scores = {c["name"]: c.get("rule_score", c["match_score"]) for c in records}
            assert scores == {"林样例": 81, "陈样例": 75, "周样例": 75}, scores
            assert "入库 3 人" in widget.summary_var.get(), widget.summary_var.get()
            widget.close_dialog()
            print("PASS GUI batch import: 81/75/75")
            widget = batch()
            assert "重复跳过 3 人" in widget.summary_var.get() + widget.summary_detail_var.get()
            widget.close_dialog()
            assert len(load_candidates_all(sandbox / "candidates_all.json")) == 3
            print("PASS GUI duplicate import: 3 skipped")
            candidate = next(c for c in records if c["name"] == "陈样例")
            with patch.object(gui_main.messagebox, "ask_confirmation", return_value=True):
                app._confirm_manual_review(None, candidate=candidate)
            saved = load_candidates_all(sandbox / "candidates_all.json")
            assert next(c for c in saved if c["name"] == "陈样例")["review_passed_at"]
            print("PASS GUI review persisted")
            app.result_job_var.set(JOB)
            app.result_view_var.set("外部导入")
            app.refresh_results(force=True)
            output = sandbox / "acceptance.xlsx"
            with patch.object(gui_main.filedialog, "asksaveasfilename", return_value=str(output)):
                app.export_excel()
            wait_for(root, lambda: output.exists() and not app.status_bar_left_var.get().startswith("正在导出"), errors)
            workbook = load_workbook(output)
            values = list(workbook.active.values)
            assert all(any(name in str(cell) for row in values for cell in row)
                       for name in ("林样例", "陈样例", "周样例"))
            workbook.close()
            print("PASS GUI Excel export reopened with all 3 samples")
            app.on_closing()
            root = tk.Tk()
            root.report_callback_exception = lambda kind, value, trace: errors.append(str(value))
            app = new_app()
            app.show_page_result()
            app.result_view_var.set("外部导入")
            app.refresh_results(force=True)
            assert len(app.result_tree.get_children()) == 3
            assert next(c for c in load_candidates_all(sandbox / "candidates_all.json") if c["name"] == "陈样例")["review_passed_at"]
            assert not errors, errors
            app.on_closing()
            print("PASS GUI reopen: 3 records and review preserved")


if __name__ == "__main__":
    main()
