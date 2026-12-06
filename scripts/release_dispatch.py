"""Local driver for the repository's single formal-release control plane.

The default mode runs a local, mutation-free release preview.  Execution
requires ``--execute`` plus the exact authorization text ``确认正式发布 vX.Y``.
The driver dispatches the GitHub staging workflow, binds to the exact run it
created (or safely reuses an active matching run), waits for completion, then
publishes the verified GitHub source and mirrors its artifacts to Gitee from
this machine.  It then synchronizes ``latest.json`` and runs the public release
verifier.

``scripts/release_ci.py`` remains the single deterministic mutation contract;
this driver decides whether its hosted staging or local finalization phase is
needed for an idempotent resume.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for import_path in (BASE_DIR, SCRIPTS_DIR):
    if str(import_path) not in sys.path:
        sys.path.insert(0, str(import_path))

from release_workspace import product_root  # noqa: E402

BASE_DIR = product_root(BASE_DIR)

import build  # noqa: E402
import release_ci  # noqa: E402
import release_native_acceptance  # noqa: E402
import release_content_review  # noqa: E402
import release_prepare  # noqa: E402
import release_retry  # noqa: E402
import release_runtime  # noqa: E402
from subprocess_utils import hidden_subprocess  # noqa: E402

subprocess = hidden_subprocess(subprocess)


DEFAULT_RUN_DISCOVERY_TIMEOUT = 90
DEFAULT_RELEASE_TIMEOUT = 60 * 60
DEFAULT_POLL_INTERVAL = 5
DEFAULT_ACTION_STALL_TIMEOUT = 10 * 60
ACTIVE_RUN_STATES = {"queued", "in_progress", "pending", "requested", "waiting"}


class ReleaseDispatchError(RuntimeError):
    """The local formal-release driver could not satisfy its contract."""


def _fail(message: str) -> None:
    raise ReleaseDispatchError(message)


def _run(
    args: list[str],
    *,
    check: bool = True,
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=BASE_DIR,
        check=check,
        capture_output=capture_output,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_text(*args: str) -> str:
    result = _run(["git", *args], capture_output=True)
    return result.stdout.strip()


def _run_external(args: list[str], label: str) -> subprocess.CompletedProcess[str]:
    result = release_retry.run_cli_with_retries(_run, args, label)
    if result.returncode != 0:
        _fail(f"{label}失败：{release_retry.command_detail(result)}")
    return result


def expected_authorization(version: str) -> str:
    return f"确认正式发布 v{version}"


def validate_authorization(version: str, authorization: str) -> None:
    expected = expected_authorization(version)
    if authorization != expected:
        _fail(f"正式发布授权不匹配：必须准确填写 {expected!r}")


def _run_github_json_query(args: list[str], label: str) -> Any:
    """Run one read-only gh query with bounded retries for transient failures."""
    try:
        return release_retry.run_json_query_with_retries(_run, args, label)
    except release_retry.RetryExhausted as exc:
        _fail(str(exc))


def _list_release_runs() -> list[dict[str, Any]]:
    data = _run_github_json_query(
        [
            "gh", "run", "list",
            "--workflow", "release.yml",
            "--event", "workflow_dispatch",
            "--limit", "30",
            "--json",
            "databaseId,displayTitle,headSha,status,conclusion,url,"
            "createdAt,startedAt,updatedAt",
        ],
        "读取 GitHub 暂存工作流运行列表",
    )
    if not isinstance(data, list):
        _fail("无法读取 GitHub 暂存工作流运行列表")
    return data


def _matching_runs(
    runs: list[dict[str, Any]],
    version: str,
    release_sha: str,
) -> list[dict[str, Any]]:
    title = f"Release v{version}"
    return [
        run for run in runs
        if str(run.get("displayTitle") or "") == title
        and run.get("headSha") == release_sha
    ]


def _active_run(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next(
        (
            run for run in runs
            if str(run.get("status") or "").lower() in ACTIVE_RUN_STATES
        ),
        None,
    )


def _completed_run(
    runs: list[dict[str, Any]],
    conclusion: str,
) -> dict[str, Any] | None:
    expected = conclusion.lower()
    return next(
        (
            run for run in runs
            if str(run.get("status") or "").lower() == "completed"
            and str(run.get("conclusion") or "").lower() == expected
        ),
        None,
    )


def _rerun_failed_jobs(run: dict[str, Any]) -> dict[str, Any]:
    run_id = int(run.get("databaseId") or 0)
    if run_id <= 0:
        _fail("失败的 GitHub 暂存任务缺少 run ID")
    _run_external(
        ["gh", "run", "rerun", str(run_id), "--failed"],
        f"重跑 Actions run #{run_id} 的失败 job",
    )
    deadline = time.monotonic() + 60
    while True:
        current = _run_view(run_id)
        status = str(current.get("status") or "").lower()
        conclusion = str(current.get("conclusion") or "").lower()
        if status != "completed" or conclusion != "failure":
            return {**run, **current}
        if time.monotonic() >= deadline:
            _fail(f"Actions run #{run_id} 已接受重跑，但状态未刷新")
        time.sleep(2)


def _working_tree_clean() -> bool:
    return not bool(_git_text("status", "--porcelain"))


def preflight(version: str, *, approved_content_sha: str = "") -> dict[str, Any]:
    """Run the local strict gate and return the immutable release plan."""
    version = release_prepare.normalize_version(version)
    if _git_text("branch", "--show-current") != "master":
        _fail("正式发布只能从本地 master 触发")
    if not _working_tree_clean():
        _fail("正式发布前工作区必须干净")

    _run_external(
        ["gh", "auth", "status", "--hostname", "github.com"],
        "检查 GitHub 登录状态",
    )
    _run_external(["git", "fetch", "origin"], "拉取 GitHub 更新")
    _run_external(["git", "fetch", "gitee"], "拉取 Gitee 更新")
    head_sha = _git_text("rev-parse", "HEAD")
    origin_master = _git_text("rev-parse", "origin/master")
    gitee_master = _git_text("rev-parse", "gitee/master")
    if origin_master != gitee_master:
        _fail("GitHub/Gitee master 不一致，拒绝正式发布")
    if head_sha != origin_master:
        _fail("本地 master 不是最新 origin/master")

    try:
        gate = release_ci.prepare_release(
            version,
            expected_authorization(version),
            approved_content_sha=approved_content_sha,
            dry_run=True,
            reuse_reviewed_gate=bool(approved_content_sha),
        )
    except (
        release_ci.ReleaseAutomationError,
        release_content_review.ReleaseContentReviewError,
        SystemExit,
    ) as exc:
        _fail(f"正式发布严格门禁未通过：{exc}")

    runs = _matching_runs(_list_release_runs(), version, gate["release_sha"])
    staged = (
        gate["resume"] == "true"
        and gate["needs_windows"] == "false"
        and gate["needs_macos"] == "false"
    )
    published = False
    verification: dict[str, Any] = {}
    if staged:
        published = bool(build._verify_release_remote_state(version))
        if published:
            endpoint_result = release_ci.verify_public_endpoints(version)
            verification = {
                "manifest_sha": origin_master,
                "verified_at": datetime.now().isoformat(timespec="seconds"),
                **endpoint_result,
            }
    return {
        "version": version,
        "release_sha": gate["release_sha"],
        "tag": gate["tag"],
        "resume": gate["resume"],
        "needs_windows": gate["needs_windows"],
        "needs_macos": gate["needs_macos"],
        "release_title": gate["release_title"],
        "release_body": gate["release_body"],
        "content_sha": gate["content_sha"],
        "staged": staged,
        "published": published,
        "verification": verification,
        "runs": runs,
    }


def _print_plan(plan: dict[str, Any]) -> None:
    print(f"\n>>> {plan['tag']} 正式发布预览")
    print(f"  发布提交: {plan['release_sha']}")
    print(f"  模式: {'断点续跑' if plan['resume'] == 'true' else '首次发布'}")
    print(f"  Windows 构建: {'需要' if plan['needs_windows'] == 'true' else '复用'}")
    print(f"  macOS 构建: {'需要' if plan['needs_macos'] == 'true' else '复用'}")
    print(f"  GitHub 暂存: {'已完成' if plan['staged'] else '待执行'}")
    print("\n>>> 发布内容审核（必须人工确认）")
    print(f"  标题: {plan['release_title']}")
    print(plan["release_body"])
    print(f"\n  内部凭证: {plan['content_sha'][:12]}")
    print(f"  RELEASE_CONTENT_SHA={plan['content_sha']}")
    if plan["published"]:
        print("  公开状态: 已完整发布")
    else:
        print("  Gitee 镜像: 将由本机串行完成")
    active = _active_run(plan["runs"])
    if active:
        print(f"  Actions: 已有运行中的任务 {active.get('url', '')}")


def verify_candidate_run(run_id: int, version: str, candidate_sha: str) -> None:
    if not isinstance(run_id, int) or run_id <= 0:
        _fail("必须提供有效的原生候选构建 run ID")
    run = _run_github_json_query(
        ["gh", "run", "view", str(run_id), "--json", "headSha,event,conclusion,displayTitle,workflowName"],
        "读取原生候选构建状态",
    )
    expected = {
        "headSha": candidate_sha,
        "event": "workflow_dispatch",
        "conclusion": "success",
        "displayTitle": f"Candidate v{version}",
        "workflowName": "Build & Stage GitHub Release",
    }
    if not isinstance(run, dict) or any(run.get(k) != value for k, value in expected.items()):
        _fail("原生候选构建未成功或并非当前审核提交")


def _dispatch_workflow(
    version: str,
    authorization: str,
    approved_content_sha: str,
    candidate_run_id: int | None = None,
) -> dict[str, Any]:
    """Persist one dispatch intent and observe uncertain requests without repeats."""
    release_sha = _git_text("rev-parse", "origin/master")
    identity = {
        "version": version, "release_sha": release_sha,
        "approved_content_sha": approved_content_sha,
        "candidate_run_id": candidate_run_id,
        "workflow": "release.yml", "ref": "master",
    }
    directory = BASE_DIR / "dist" / "release-recovery"
    path = directory / f"dispatch-v{release_prepare.normalize_version(version)}.json"
    directory.mkdir(parents=True, exist_ok=True)

    def save(intent):
        descriptor, temporary_name = tempfile.mkstemp(prefix=".dispatch-", suffix=".tmp", dir=directory)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(intent, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                directory_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)

    def bind(intent, run):
        run_id = run.get("databaseId")
        if (type(run_id) is not int or run_id <= 0
                or not _matching_runs([run], version, release_sha)
                or run_id in intent["previous_run_ids"]):
            _fail("观察到的工作流不匹配持久化触发请求，禁止重新触发")
        intent.update(state="bound", run_id=run_id)
        save(intent)
        return run

    def observe(intent):
        try:
            run = _discover_new_run(version, release_sha, set(intent["previous_run_ids"]))
        except Exception:
            intent["state"] = "unknown"
            save(intent)
            _fail("工作流触发结果尚未确定；请求凭证已保留，续跑仅观察，禁止重复触发")
        return bind(intent, run)

    intent = None
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file():
            _fail("工作流触发请求凭证不是常规文件")
        try:
            intent = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _fail("无法验证工作流触发请求凭证，禁止重新触发")
        if (not isinstance(intent, dict) or intent.get("schema") != 1
                or intent.get("identity") != identity
                or not isinstance(intent.get("previous_run_ids"), list)
                or any(type(value) is not int or value <= 0 for value in intent["previous_run_ids"])
                or intent.get("state") not in {"in_flight", "accepted", "unknown", "bound", "rejected"}):
            _fail("已有工作流触发请求凭证与本次发布不一致，禁止覆盖或重新触发")
        if intent["state"] == "bound":
            run_id = intent.get("run_id")
            if type(run_id) is not int or run_id <= 0:
                _fail("已绑定触发请求缺少有效 run ID")
            run = _run_view(run_id)
            if run.get("databaseId") != run_id:
                _fail("实际工作流 run ID 与触发请求不一致")
            return bind(intent, run)
        if intent["state"] != "rejected":
            return observe(intent)

    # Only an absent intent or an explicitly rejected request permits a POST.
    previous_ids = {
        int(run.get("databaseId") or 0)
        for run in _matching_runs(_list_release_runs(), version, release_sha)
        if int(run.get("databaseId") or 0) > 0
    }
    intent = {"schema": 1, "identity": identity,
              "previous_run_ids": sorted(previous_ids), "state": "in_flight"}
    save(intent)
    args = [
        "gh", "workflow", "run", "release.yml",
        "--ref", "master",
        "-f", f"version={version}",
        "-f", f"authorization={authorization}",
        "-f", f"content_sha={approved_content_sha}",
        "-f", "dry_run=false",
    ]
    if candidate_run_id is not None:
        args.extend(["-f", f"candidate_run_id={candidate_run_id}"])
    try:
        result = _run(args, check=False, capture_output=True)
    except FileNotFoundError:
        intent.update(state="rejected", rejection="local_client_missing")
        save(intent)
        _fail("本机触发客户端不存在；请求未发送，修复后可安全续跑")
    except (OSError, subprocess.SubprocessError):
        intent["state"] = "unknown"
        save(intent)
        return observe(intent)
    if result.returncode == 0:
        intent["state"] = "accepted"
        save(intent)
        return observe(intent)
    # Only explicit service rejection or local argument rejection proves that
    # no dispatch occurred. Do not classify timeouts/5xx using retry heuristics.
    detail = (result.stderr or result.stdout or "").lower()
    rejected = re.search(r"\bhttp\s+(?:400|401|403|404|405|409|410|422|429)\b", detail)
    if rejected or any(marker in detail for marker in ("unknown flag", "unknown option", "invalid argument")):
        intent.update(state="rejected", rejection="explicit_request_rejection")
        save(intent)
        _fail("GitHub 明确拒绝工作流触发请求；未自动重试，修复后可安全续跑")
    intent["state"] = "unknown"
    save(intent)
    return observe(intent)


def _discover_new_run(
    version: str,
    release_sha: str,
    previous_ids: set[int],
    *,
    timeout: int = DEFAULT_RUN_DISCOVERY_TIMEOUT,
    poll_interval: int = 3,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        matching = _matching_runs(_list_release_runs(), version, release_sha)
        new_runs = [
            run for run in matching
            if int(run.get("databaseId") or 0) not in previous_ids
        ]
        if new_runs:
            return new_runs[0]
        if time.monotonic() >= deadline:
            _fail("GitHub 已接受触发请求，但未能定位对应的暂存工作流 run")
        time.sleep(poll_interval)


def _run_view(run_id: int) -> dict[str, Any]:
    data = _run_github_json_query(
        [
            "gh", "run", "view", str(run_id),
            "--json", "databaseId,displayTitle,headSha,status,conclusion,url,jobs",
        ],
        f"读取 Actions run #{run_id}",
    )
    if not isinstance(data, dict):
        _fail(f"无法读取 Actions run #{run_id}")
    return data


def _progress_signature(run: dict[str, Any]) -> tuple[Any, ...]:
    jobs = tuple(
        (
            job.get("name"),
            str(job.get("status") or "").lower(),
            str(job.get("conclusion") or "").lower(),
            tuple(
                (
                    step.get("name"),
                    str(step.get("status") or "").lower(),
                    str(step.get("conclusion") or "").lower(),
                )
                for step in (job.get("steps") or [])
            ),
        )
        for job in (run.get("jobs") or [])
    )
    return (
        str(run.get("status") or "").lower(),
        str(run.get("conclusion") or "").lower(),
        jobs,
    )


def _print_progress(run: dict[str, Any]) -> None:
    print(
        f"  Actions: {run.get('status') or 'unknown'}"
        + (f" / {run.get('conclusion')}" if run.get("conclusion") else "")
    )
    for job in run.get("jobs") or []:
        status = job.get("conclusion") or job.get("status") or "unknown"
        print(f"    - {job.get('name', 'job')}: {status}")


def wait_for_run(
    run_id: int,
    *,
    timeout: int = DEFAULT_RELEASE_TIMEOUT,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    stall_timeout: int = DEFAULT_ACTION_STALL_TIMEOUT,
) -> dict[str, Any]:
    """Wait for one exact workflow run and stop on any non-success result."""
    now = time.monotonic()
    deadline = now + timeout
    last_progress_at = now
    previous_signature: tuple[Any, ...] | None = None
    while True:
        run = _run_view(run_id)
        signature = _progress_signature(run)
        now = time.monotonic()
        if signature != previous_signature:
            _print_progress(run)
            previous_signature = signature
            last_progress_at = now
        status = str(run.get("status") or "").lower()
        if status == "completed":
            if str(run.get("conclusion") or "").lower() != "success":
                _fail(
                    f"GitHub 暂存工作流失败：{run.get('conclusion') or 'unknown'}；"
                    f"可修复后用同一版本安全续跑：{run.get('url', '')}"
                )
            return run
        if now - last_progress_at >= stall_timeout:
            _fail(
                f"GitHub 暂存工作流超过 {stall_timeout // 60} 分钟无阶段变化；"
                f"任务仍保留在 GitHub，可检查后安全续跑：{run.get('url', '')}"
            )
        if now >= deadline:
            _fail(f"等待 GitHub 暂存超时，工作流仍在运行：{run.get('url', '')}")
        time.sleep(poll_interval)


def _synchronize_local_master() -> str:
    """Fast-forward local master only after both remote masters agree."""
    if _git_text("branch", "--show-current") != "master" or not _working_tree_clean():
        _fail("正式发布已完成，但本地 master 无法安全自动同步")
    _run_external(["git", "fetch", "origin"], "拉取 GitHub 发布结果")
    _run_external(["git", "fetch", "gitee"], "拉取 Gitee 发布结果")
    local_sha = _git_text("rev-parse", "HEAD")
    origin_master = _git_text("rev-parse", "origin/master")
    gitee_master = _git_text("rev-parse", "gitee/master")
    if origin_master != gitee_master:
        _fail("正式发布已完成，但 GitHub/Gitee master 尚未一致")
    if local_sha != origin_master:
        if not release_prepare._is_ancestor(local_sha, origin_master):
            _fail("正式发布已完成，但本地 master 与远端发生分叉")
        _run(["git", "merge", "--ff-only", "origin/master"])
    return origin_master


def _project_python() -> str:
    """Keep release verification in the already selected release interpreter."""
    return sys.executable


def _verify_public_release(version: str) -> None:
    """Verify the product through tool APIs without executing its build CLI."""
    if not build._verify_release_remote_state(version):
        _fail("公开发布远端状态核验失败")
    release_ci.verify_public_endpoints(version)


def _finish_success(
    version: str,
    run: dict[str, Any] | None,
    *,
    already_published: bool = False,
    verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    master_sha = _synchronize_local_master()
    verification = verification or {}
    if verification.get("manifest_sha") == master_sha:
        print("  [复用] 已保存的完整公开验收凭证与当前 master 一致")
    else:
        _verify_public_release(version)
    print(f"\n[OK] v{version} 正式发布已完成并通过公开验收")
    print(f"  master: {master_sha}")
    if run:
        print(f"  Actions: {run.get('url', '')}")
    return {
        "mode": "already_published" if already_published else "published",
        "version": version,
        "master_sha": master_sha,
        "run": run,
        "verification": verification,
    }


def dispatch_release(
    version: str,
    *,
    execute: bool = False,
    authorization: str = "",
    approved_content_sha: str = "",
    timeout: int = DEFAULT_RELEASE_TIMEOUT,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    stall_timeout: int = DEFAULT_ACTION_STALL_TIMEOUT,
    acceptance_file: Path | None = None,
    candidate_run_id: int | None = None,
) -> dict[str, Any]:
    """Preview, dispatch, monitor, and verify one formal release."""
    version = release_prepare.normalize_version(version)
    if execute:
        validate_authorization(version, authorization)
    plan = preflight(
        version,
        approved_content_sha=approved_content_sha if execute else "",
    )
    _print_plan(plan)
    if not execute:
        print("\n未触发 GitHub Actions，也未创建标签或 Release。")
        print(f"精确授权：{expected_authorization(version)}")
        return {"mode": "preview", "plan": plan}

    try:
        release_content_review.require_approved_content(plan, approved_content_sha)
    except release_content_review.ReleaseContentReviewError as exc:
        _fail(str(exc))

    if plan["published"]:
        return _finish_success(
            version,
            _completed_run(plan["runs"], "success"),
            already_published=True,
            verification=plan["verification"],
        )

    needs_acceptance = release_native_acceptance.required(version)
    if needs_acceptance and acceptance_file is not None and not plan["staged"]:
        _fail("原生验收凭证只能用于已暂存的正式包；不得重新构建代替验收")
    if needs_acceptance and not plan["staged"] and not _active_run(plan["runs"]) and not candidate_run_id:
        _fail("必须提供已完成的原生候选构建 run ID，禁止重复构建")

    # Fail before spending hosted build minutes when the local mirror cannot
    # possibly complete. This check is read-only and never prints the token.
    release_ci.require_local_gitee_access()

    run = _active_run(plan["runs"])
    if run:
        print(f"\n[续跑] 复用已在运行的 GitHub 暂存任务：{run.get('url', '')}")
    elif not plan["staged"]:
        failed = _completed_run(plan["runs"], "failure")
        if failed:
            print(
                "\n[续跑] 复用同版本、同提交的成功构建，"
                "仅重跑上次失败的 Actions job"
            )
            run = _rerun_failed_jobs(failed)
        else:
            previous_ids = {
                int(item.get("databaseId") or 0)
                for item in _list_release_runs()
            }
            print("\n>>> 触发 Build & Stage GitHub Release")
            candidate_kwargs = {"candidate_run_id": candidate_run_id} if candidate_run_id else {}
            dispatched = _dispatch_workflow(version, authorization, approved_content_sha, **candidate_kwargs)
            run = dispatched if isinstance(dispatched, dict) else _discover_new_run(version, plan["release_sha"], previous_ids)
            print(f"  [OK] 已定位 Actions run：{run.get('url', '')}")
    else:
        print("\n[续跑] GitHub Draft 与全部发布附件已完整，跳过 Actions")
        run = _completed_run(plan["runs"], "success")

    completed = None
    if run:
        release_ci.record_actions_run(version, plan["release_sha"], run)
        try:
            completed = wait_for_run(
                int(run["databaseId"]),
                timeout=timeout,
                poll_interval=poll_interval,
                stall_timeout=stall_timeout,
            )
        except BaseException:
            try:
                current = _run_view(int(run["databaseId"]))
                release_ci.record_actions_run(
                    version, plan["release_sha"], current,
                )
            except Exception:
                pass
            raise
        release_ci.record_actions_run(version, plan["release_sha"], completed)

    if needs_acceptance and acceptance_file is None:
        assets = build._verify_github_release_assets_complete(plan["tag"])
        if assets is None:
            _fail("暂存附件不完整，不能进入原生验收")
        try:
            identities = release_native_acceptance.asset_identity(
                assets, release_ci._release_artifacts(version), build._asset_digest_sha256
            )
            pending = release_native_acceptance.template(
                version, plan["release_sha"],
                _git_text("rev-parse", f"{plan['release_sha']}^{{tree}}"), identities,
            )
            pending["candidate_run_id"] = candidate_run_id
            pending["stage_run_id"] = (completed or run or {}).get("databaseId")
        except (ValueError, TypeError, KeyError) as exc:
            _fail(str(exc))
        build.DIST_DIR.mkdir(parents=True, exist_ok=True)
        template_path = build.DIST_DIR / f"native-acceptance-v{version}.json"
        if template_path.exists():
            existing = json.loads(template_path.read_text(encoding="utf-8"))
            if any(existing.get(key) != pending[key] for key in ("version", "release_sha", "source_tree", "assets")):
                _fail("已有验收模板对应不同附件；保留旧文件，禁止覆盖")
        else:
            template_path.write_text(json.dumps(pending, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        release_ci._write_release_state(
            version, plan["release_sha"], "native_acceptance", "pending",
            details={"template": str(template_path), "assets": identities},
        )
        print(f"\n>>> 正式包已暂存，等待双端原生验收：{template_path}")
        return {"mode": "awaiting_native_acceptance", "template": str(template_path),
                "release_sha": plan["release_sha"], "actions_run": completed or run}

    print("\n>>> 本机校验并公开 GitHub 主源，随后镜像 Gitee")
    kwargs = {"acceptance_file": acceptance_file} if needs_acceptance else {}
    verification = release_ci.finalize_release_local(
        version, authorization, plan["release_sha"], approved_content_sha, **kwargs,
    )
    return _finish_success(
        version,
        completed or run,
        verification=verification,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="正式发布本地触发、监控与验收")
    parser.add_argument("--version", required=True, help="正式发布版本，不带 v 前缀")
    parser.add_argument("--execute", action="store_true", help="触发正式发布工作流")
    parser.add_argument("--authorization", default="", help="精确授权文本")
    parser.add_argument(
        "--approved-content-sha", default="",
        help="由预览步骤生成的内部发布内容凭证",
    )
    parser.add_argument("--native-acceptance", type=Path, help="双端实际暂存包验收凭证")
    parser.add_argument("--candidate-run-id", type=int, help="已完成的原生候选构建 run ID")
    parser.add_argument("--timeout", type=int, default=DEFAULT_RELEASE_TIMEOUT)
    parser.add_argument("--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL)
    parser.add_argument(
        "--stall-timeout",
        type=int,
        default=DEFAULT_ACTION_STALL_TIMEOUT,
        help="Actions 状态无阶段变化的最长秒数",
    )
    return parser


def main() -> int:
    release_runtime.run_in_release_venv(__file__)
    args = _build_parser().parse_args()
    try:
        dispatch_release(
            args.version,
            execute=args.execute,
            authorization=args.authorization,
            approved_content_sha=args.approved_content_sha,
            timeout=args.timeout,
            poll_interval=args.poll_interval,
            stall_timeout=args.stall_timeout,
            acceptance_file=args.native_acceptance,
            candidate_run_id=args.candidate_run_id,
        )
    except (
        ReleaseDispatchError,
        release_ci.ReleaseAutomationError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"[错误] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
