"""Exercise the source GUI import/review/export/reopen flow with isolated samples.

Run with a real display (Linux may use Xvfb). This is not native EXE/DMG acceptance.
All app modules/configuration are copied into a fresh temporary directory first.
"""
from __future__ import annotations

import json
import hashlib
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
            rejected_candidate = next(c for c in records if c["name"] == "周样例")
            app._open_candidate_review_workbench(rejected_candidate, candidates=records)
            app._show_candidate_review_view("detail")
            detail = app.candidate_review_detail_text.get("1.0", "end")
            assert "经验不足：要求3年，实际1年" in detail, detail
            assert "参考分构成" in detail and "经验：未设置硬性要求" not in detail
            app.candidate_review_window.destroy()
            app.candidate_review_window = None
            print("PASS rejected review explains actual experience requirement separately")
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
            # Real worker/scoring/persistence/UI callbacks with only AI transport
            # replaced by a deterministic synthetic result. No CLI/account access.
            import llm_eval
            candidate = next(c for c in records if c["name"] == "林样例")
            app._open_candidate_review_workbench(candidate, candidates=records)
            review_window = app.candidate_review_window
            app._show_candidate_review_view("detail")
            assert "匹配分 81" in app.candidate_review_meta_var.get()
            app.api_config = {"api_provider": "codex", "base_url": "codex://local", "model": "synthetic"}
            with (
                patch.object(llm_eval, "_call_llm_api", return_value=llm_eval.LLMEvalResult(
                    success=True, adjustment=5, reason="合成评估刷新验证", model="synthetic",
                )),
                patch.object(gui_main.messagebox, "ask_confirmation", return_value=True),
                patch.object(gui_main.messagebox, "show_result"),
            ):
                assert app._retry_external_resume_evaluation(candidate, parent=review_window)
                wait_for(root, lambda: not app._ai_evaluating_ids, errors)
            assert app.candidate_review_window is review_window
            assert "匹配分 86" in app.candidate_review_meta_var.get(), app.candidate_review_meta_var.get()
            assert "合成评估刷新验证" in app.candidate_review_detail_text.get("1.0", "end")
            assert app._candidate_review_view_name == "detail"
            print("PASS open GUI review refreshed after synthetic AI evaluation: 81 -> 86")
            review_window.destroy()
            app.candidate_review_window = None
            app.api_config = {}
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
            exported = [dict(zip(values[0], row)) for row in values[1:]]
            rejected = next(row for row in exported if row["姓名"] == "周样例")
            assert rejected["匹配分"] == 0 and rejected["参考匹配分"] == 75
            assert "不含 AI" in rejected["参考分说明"]
            assert "经验不足：要求3年，实际1年" in rejected["评分解释"]
            assert "经验：未设置硬性要求" not in rejected["评分解释"]
            assert next(row for row in exported if row["姓名"] == "林样例")["匹配分"] == 86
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
            print("PASS GUI reopen: 3 records and review preserved")
            # Exercise actual settings controls and migration service with an
            # isolated location file. No native environment or user paths are changed.
            import paths
            with tempfile.TemporaryDirectory(prefix="boss-directory-switch-") as other_directory:
                location_root = Path(other_directory)
                default = location_root / "default"
                target = location_root / "destination"
                target.mkdir()
                with (
                    patch.object(paths, "_frozen_desktop", return_value=True),
                    patch.object(paths, "get_default_data_dir", return_value=default),
                    patch.object(gui_main.BossFilterGUI, "_schedule_api_key_resolution"),
                ):
                    paths._write_json(paths._location_file(), {"active": str(sandbox)})
                    app.show_page_api()
                    root.update_idletasks()
                    widgets = list(descendants(app.data_maintenance_card))
                    assert any(str(w.cget("text")) == "数据目录：" + str(sandbox)
                               for w in widgets if w.winfo_class() == "TLabel")
                    buttons = {str(w.cget("text")): w for w in widgets if w.winfo_class() == "TButton"}
                    with patch.object(gui_main, "_open_containing_folder") as open_folder:
                        buttons["打开数据目录"].invoke()
                    open_folder.assert_called_once_with(str(sandbox / "job_config.json"))
                    with patch.object(gui_main.filedialog, "askdirectory", return_value=str(target)), \
                            patch.object(gui_main.messagebox, "ask_confirmation", return_value=False):
                        buttons["更改数据目录"].invoke()
                    assert "pending" not in paths._location_state()
                    with patch.object(gui_main.filedialog, "askdirectory", return_value=str(target)), \
                            patch.object(gui_main.messagebox, "ask_confirmation", return_value=True), \
                            patch.object(gui_main.messagebox, "showinfo"):
                        buttons["更改数据目录"].invoke()
                    assert paths.get_base_dir() == sandbox
                    assert not list(target.iterdir())
                    assert paths._location_state()["pending"] == str(target)
                    app.on_closing()
                    before = paths._snapshot(paths._legacy_entries(sandbox), sandbox)
                    assert paths.initialize_runtime_data() == target
                    assert paths.get_base_dir() == target
                    assert paths._snapshot(paths._legacy_entries(target), target) == before
                    assert paths._snapshot(paths._legacy_entries(sandbox), sandbox) == before
                    assert paths.initialize_runtime_data() == target
                    assert hashlib.sha256((target / "candidates_all.json").read_bytes()).digest() == hashlib.sha256((sandbox / "candidates_all.json").read_bytes()).digest()
                    assert len(load_candidates_all(target / "candidates_all.json")) == 3
                    assert not errors, errors
                    print("PASS settings open/cancel/change directory; verified restart migration keeps source and three records")


if __name__ == "__main__":
    main()
