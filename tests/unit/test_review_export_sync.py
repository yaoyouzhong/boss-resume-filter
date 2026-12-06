"""Synthetic score semantics and open review snapshot regressions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openpyxl import load_workbook

import bossmaster
import candidate_presenter
import gui_main


def test_rejected_excel_keeps_actual_score_and_separate_rule_reference():
    candidate = {
        "geek_id": "ext-synthetic", "name": "周样例", "source": "external",
        "job_name": "合成岗位", "match_score": 0, "rule_score": 75,
        "qualification_status": "rejected", "qualification_reasons": ["经验不足：要求3年，实际1年"],
        "score_explanation": ["【评分构成】", "基础分：25", "【硬条件检查】", "经验：未设置硬性要求"],
        "resume_eval_adjustment": 5, "resume_eval_reason": "仅供参考的合成意见",
    }
    with TemporaryDirectory() as directory:
        output = Path(directory) / "export.xlsx"
        assert bossmaster.export_to_excel([candidate], str(output), preserve_input=True)
        workbook = load_workbook(output, data_only=True)
        try:
            for sheet in (workbook["全部候选人"], workbook["合成岗位"]):
                rows = list(sheet.values)
                row = dict(zip(rows[0], rows[1]))
                assert row["匹配分"] == 0
                assert row["参考匹配分"] == 75
                assert "规则" in row["参考分说明"] and "不含 AI" in row["参考分说明"]
                assert "不改变淘汰结论" in row["参考分说明"]
                assert row["简历评估"] == "+5"
                assert "经验不足：要求3年，实际1年" in row["评分解释"]
                assert "参考分构成" in row["评分解释"]
                assert "未设置硬性要求" not in row["评分解释"]
            summary = list(workbook["统计摘要"].values)
            assert dict(zip(summary[0], summary[1]))["平均分"] == "0.0"
        finally:
            workbook.close()
    assert candidate["match_score"] == 0 and candidate["rule_score"] == 75
    assert candidate["score_explanation"][-1] == "经验：未设置硬性要求"


def test_ordinary_score_explanation_preserves_actual_hard_condition_checks():
    lines = ["【评分构成】", "基础分：25", "【硬条件检查】", "经验：未设置硬性要求"]
    candidate = {"source": "external", "qualification_status": "qualified", "match_score": 75,
                 "rule_score": 75, "score_explanation": lines}
    assert candidate_presenter.format_score_explanation_lines(candidate) == lines


def test_result_refresh_updates_open_review_from_full_persisted_snapshot():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "candidates.json"
        stale = {"geek_id": "same", "job_uuid": "c368c3b9-e03e-4c20-ae5b-d47fd97bce50", "job_name": "岗位一", "match_score": 81}
        other = {"geek_id": "same", "job_uuid": "d368c3b9-e03e-4c20-ae5b-d47fd97bce51", "job_name": "岗位二", "match_score": 70}
        current = {**stale, "match_score": 50, "llm_evaluated": True, "llm_reason": "合成评估新结果"}
        path.write_text(json.dumps([current, other]), encoding="utf-8")
        app = gui_main.BossFilterGUI.__new__(gui_main.BossFilterGUI)
        app.result_tree = Mock()
        app.result_tree.get_children.return_value = []
        for attr, value in (("result_job_var", "岗位一"), ("result_view_var", "推荐候选人"),
                            ("result_show_blacklist_var", False)):
            variable = Mock()
            variable.get.return_value = value
            setattr(app, attr, variable)
        app.colors = {"bg_tree_tag_high": "white", "bg_tree_tag_mid": "white", "bg_tree_tag_low": "white"}
        app._sort_bound = True
        app._toggle_result_empty_state = Mock()
        app._update_result_review_button_state = Mock()
        app.append_log = Mock()
        app.candidate_review_window = Mock()
        app.candidate_review_window.winfo_exists.return_value = True
        app._candidate_review_candidates = [other, stale]
        app._candidate_review_index = 1
        app._render_candidate_review_workbench = Mock()
        with patch.object(gui_main, "CANDIDATES_PATH", path):
            app.refresh_results(force=True)
        app.append_log.assert_not_called()
        assert app.result_tree_data == []  # AI result moved outside the active table view.
        assert [c["match_score"] for c in app._candidate_review_candidates] == [70, 50]
        assert app._candidate_review_candidates[1]["llm_reason"] == "合成评估新结果"
        assert app._candidate_review_index == 1
        app._render_candidate_review_workbench.assert_called_once()
        # Review can also be opened from home/todo before the result page exists.
        app.result_tree = None
        current["match_score"] = 49
        path.write_text(json.dumps([current, other]), encoding="utf-8")
        app._render_candidate_review_workbench.reset_mock()
        with patch.object(gui_main, "CANDIDATES_PATH", path):
            app.refresh_results(force=True)
        assert app._candidate_review_candidates[1]["match_score"] == 49
        assert app._candidate_review_index == 1
        app._render_candidate_review_workbench.assert_called_once()


def test_stats_refresh_skips_uninitialized_page_without_marking_cache():
    app = gui_main.BossFilterGUI.__new__(gui_main.BossFilterGUI)
    app.stats_page = None
    app._stats_tree_fingerprint = None
    app._load_stats_candidates = Mock()
    app.append_log = Mock()
    app.refresh_stats()
    app._load_stats_candidates.assert_not_called()
    app.append_log.assert_not_called()
    assert app._stats_tree_fingerprint is None


def test_stats_refresh_only_caches_successful_render_and_retries():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "candidates.json"
        path.write_text("[]", encoding="utf-8")
        app = gui_main.BossFilterGUI.__new__(gui_main.BossFilterGUI)
        app.stats_page = Mock()
        app.stats_tree = Mock()
        app.stats_tree.winfo_exists.return_value = True
        app.stats_tree.get_children.return_value = []
        app.stats_summary_vars = {key: Mock() for key in ("total", "strong", "recommended", "greeted")}
        app._stats_tree_fingerprint = None
        app._load_stats_candidates = Mock(return_value=[{"name": "合成", "match_score": 81, "job_name": "岗位"}])
        app.append_log = Mock()
        app.colors = {}
        app.stats_tree.insert.side_effect = [RuntimeError("synthetic render failure"), None]
        with patch.object(gui_main, "CANDIDATES_PATH", path):
            app.refresh_stats()
            assert app._stats_tree_fingerprint is None
            app.append_log.assert_called_once()
            assert "synthetic render failure" in str(app.append_log.call_args)
            app.refresh_stats()
            assert app._stats_tree_fingerprint is not None
            app.stats_summary_vars["total"].set.assert_called_with("1")
            app.refresh_stats()
            assert app._load_stats_candidates.call_count == 2
            assert app.stats_tree.insert.call_count == 2
