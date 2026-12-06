"""Deterministic, single-authorization delivery for ordinary pull requests.

The default mode is mutation-free: it validates the branch, runs the local
gate, and prints the actions that an authorized execution would perform.
External writes require both ``--execute`` and the exact authorization text
``一键交付分支 <branch>``.

The workflow deliberately stops instead of resolving divergence, conflicts,
failed tests, failed CI, or dirty worktrees.  It never rebases, force-pushes,
deletes worktrees, or starts the formal release workflow.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for import_path in (BASE_DIR, SCRIPTS_DIR):
    if str(import_path) not in sys.path:
        sys.path.insert(0, str(import_path))

import release_retry  # noqa: E402
from release_workspace import product_root  # noqa: E402
from subprocess_utils import hidden_subprocess  # noqa: E402

BASE_DIR = product_root(BASE_DIR)
subprocess = hidden_subprocess(subprocess)


DEFAULT_CHECK_TIMEOUT = 30 * 60
DEFAULT_POLL_INTERVAL = 10
DEFAULT_CHECK_STARTUP_TIMEOUT = 90
REMOTE_READ_TIMEOUT_SECONDS = 30
GITHUB_WRITE_TIMEOUT_SECONDS = 60
REMOTE_WRITE_TIMEOUT_SECONDS = 120
SUCCESS_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}
FAILURE_CONCLUSIONS = {
    "ACTION_REQUIRED",
    "CANCELLED",
    "FAILURE",
    "STALE",
    "STARTUP_FAILURE",
    "TIMED_OUT",
}


class PRDeliveryError(RuntimeError):
    """A deterministic PR delivery contract was not satisfied."""


def _configure_output_streams() -> None:
    """Keep Chinese diagnostics readable and delivery progress immediately visible."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(
                encoding="utf-8",
                errors="replace",
                line_buffering=True,
                write_through=True,
            )


def _fail(message: str) -> None:
    raise PRDeliveryError(message)


def _stream_text(value: str | bytes | None) -> str:
    """Normalize subprocess timeout output to text."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
    capture_output: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            cwd=cwd or BASE_DIR,
            check=check,
            capture_output=capture_output,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = _stream_text(exc.stdout)
        stderr = _stream_text(exc.stderr).rstrip()
        timeout_text = f"command timed out after {float(timeout or 0):g}s"
        stderr = f"{stderr}\n{timeout_text}".strip()
        result = subprocess.CompletedProcess(
            args,
            124,
            stdout=stdout,
            stderr=stderr,
        )
        if check:
            raise subprocess.CalledProcessError(
                result.returncode,
                args,
                output=result.stdout,
                stderr=result.stderr,
            ) from exc
        return result


def _git_text(*args: str, cwd: Path | None = None) -> str:
    result = _run(["git", *args], cwd=cwd, capture_output=True)
    return result.stdout.strip()


def _run_external(
    args: list[str],
    label: str,
    *,
    postcondition: Callable[[], bool] | None = None,
    cwd: Path | None = None,
    timeout: float = REMOTE_WRITE_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    attempt = 0

    def run_attempt(
        command: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        nonlocal attempt
        attempt += 1
        return _run_remote_attempt(
            command,
            label,
            attempt=attempt,
            timeout=timeout,
            cwd=cwd,
            **kwargs,
        )

    result = release_retry.run_cli_with_retries(
        run_attempt,
        args,
        label,
        postcondition=postcondition,
    )
    if result.returncode != 0:
        _fail(f"{label}失败：{release_retry.command_detail(result)}")
    return result


def _run_remote_attempt(
    args: list[str],
    label: str,
    *,
    attempt: int,
    timeout: float,
    cwd: Path | None = None,
    **kwargs: Any,
) -> subprocess.CompletedProcess[str]:
    """Run one bounded remote attempt and report its elapsed time."""
    print(
        f"  [执行] {label}（第 {attempt} 次，单次超时 {timeout:g}s）",
        flush=True,
    )
    started = time.perf_counter()
    result = _run(
        args,
        cwd=cwd,
        timeout=timeout,
        **kwargs,
    )
    elapsed = time.perf_counter() - started
    outcome = "成功" if result.returncode == 0 else f"失败({result.returncode})"
    print(
        f"  [耗时] {label}（第 {attempt} 次）{elapsed:.2f}s，{outcome}",
        flush=True,
    )
    return result


def _run_remote_json_query(args: list[str], label: str) -> Any:
    """Run one retryable JSON query with a bounded per-attempt timeout."""
    attempt = 0

    def run_attempt(
        command: list[str],
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        nonlocal attempt
        attempt += 1
        return _run_remote_attempt(
            command,
            label,
            attempt=attempt,
            timeout=REMOTE_READ_TIMEOUT_SECONDS,
            **kwargs,
        )

    return release_retry.run_json_query_with_retries(
        run_attempt,
        args,
        label,
    )


def expected_authorization(branch: str) -> str:
    return f"一键交付分支 {branch}"


def validate_authorization(branch: str, authorization: str) -> None:
    expected = expected_authorization(branch)
    if authorization != expected:
        _fail(f"交付授权不匹配：必须准确填写 {expected!r}")


def validate_branch_name(branch: str) -> str:
    branch = str(branch or "").strip()
    if not re.fullmatch(r"codex/[A-Za-z0-9._/-]+", branch):
        _fail("只允许交付 codex/<task> 普通开发分支")
    if branch.endswith("/") or "//" in branch or ".." in branch:
        _fail("分支名称无效")
    return branch


def _current_branch() -> str:
    return _git_text("branch", "--show-current")


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    result = _run(
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        check=False,
        capture_output=True,
    )
    return result.returncode == 0


def _remote_ref(remote: str, ref: str) -> str:
    output = _run_external(
        ["git", "ls-remote", remote, ref],
        f"读取 {remote}/{ref}",
        timeout=REMOTE_READ_TIMEOUT_SECONDS,
    ).stdout.strip()
    if not output:
        return ""
    return output.split()[0]


def _remote_branch_exists(remote: str, branch: str) -> bool:
    return bool(_remote_ref(remote, f"refs/heads/{branch}"))


def _push_gitee_master(expected_sha: str) -> str:
    """Push master to Gitee and converge a same-value update race."""
    target_ref = "refs/heads/master"
    current = _remote_ref("gitee", target_ref)
    if current == expected_sha:
        print("  [跳过] Gitee master 已是目标提交")
        return current

    result = release_retry.run_cli_with_retries(
        _run,
        ["git", "push", "gitee", "origin/master:master"],
        "同步 Gitee master",
        postcondition=lambda: _remote_ref("gitee", target_ref) == expected_sha,
    )
    current = _remote_ref("gitee", target_ref)
    if current == expected_sha:
        if result.returncode == 0:
            print("  [OK] Gitee master 已同步")
        else:
            print("  [OK] Gitee master 同值竞态已自动收敛")
        return current

    detail = (result.stderr or result.stdout or "git push failed").strip()
    if result.returncode != 0:
        _fail(f"Gitee master 同步失败：{detail}")
    _fail("Gitee master 推送后校验失败")


def _local_branch_exists(branch: str) -> bool:
    result = _run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        check=False,
    )
    return result.returncode == 0


def _worktree_for_branch(branch: str) -> Path | None:
    output = _git_text("worktree", "list", "--porcelain")
    target_ref = f"refs/heads/{branch}"
    for block in re.split(r"\r?\n\r?\n", output):
        path: Path | None = None
        block_branch = ""
        for line in block.splitlines():
            if line.startswith("worktree "):
                path = Path(line.removeprefix("worktree "))
            elif line.startswith("branch "):
                block_branch = line.removeprefix("branch ")
        if path is not None and block_branch == target_ref:
            return path
    return None


def _assert_clean_worktree(path: Path, label: str) -> None:
    status = _git_text("status", "--porcelain", cwd=path)
    if status:
        _fail(f"{label}存在未提交修改，拒绝自动交付")


def _assert_master_worktree_safe() -> None:
    master_worktree = _worktree_for_branch("master")
    if master_worktree is not None:
        _assert_clean_worktree(master_worktree, "本地 master 工作区")


def _assert_delivery_worktrees_clean(label: str) -> None:
    """Reject delivery when either the active or master worktree is dirty."""
    _assert_clean_worktree(BASE_DIR, label)
    _assert_master_worktree_safe()


def _run_local_gate() -> None:
    print("\n>>> 本地交付门禁")
    _run([sys.executable, "tests/run_unit_tests.py"])
    _run([sys.executable, "tests/test_import.py"])
    _run(["git", "diff", "--check", "origin/master...HEAD"])


def preflight(branch: str, *, run_tests: bool = True) -> dict[str, str]:
    """Validate a clean, conflict-free branch based on current origin/master."""
    branch = validate_branch_name(branch)
    if _current_branch() != branch:
        _fail(f"当前检出分支不是 {branch!r}")
    _assert_delivery_worktrees_clean("当前工作区")

    _run_external(
        ["gh", "auth", "status", "--hostname", "github.com"],
        "检查 GitHub 登录状态",
        timeout=REMOTE_READ_TIMEOUT_SECONDS,
    )
    _run_external(["git", "fetch", "origin"], "拉取 GitHub 更新")
    _run_external(["git", "fetch", "gitee"], "拉取 Gitee 更新")

    head_sha = _git_text("rev-parse", "HEAD")
    master_sha = _git_text("rev-parse", "origin/master")
    if head_sha == master_sha:
        _fail("分支没有需要交付的提交")
    if not _is_ancestor("origin/master", "HEAD"):
        _fail("分支未基于最新 origin/master，需人工处理分叉；自动流程不会 rebase")

    merge_probe = _run(
        ["git", "merge-tree", "--write-tree", "origin/master", "HEAD"],
        check=False,
        capture_output=True,
    )
    if merge_probe.returncode != 0:
        _fail("分支与 origin/master 存在合并冲突，拒绝自动交付")

    if run_tests:
        _run_local_gate()
    _assert_delivery_worktrees_clean("本地门禁后当前工作区")

    commit_count = _git_text("rev-list", "--count", "origin/master..HEAD")
    return {
        "branch": branch,
        "head_sha": head_sha,
        "master_sha": master_sha,
        "commit_count": commit_count,
    }


def _find_delivery_pr(branch: str, head_sha: str) -> dict[str, Any] | None:
    try:
        candidates = _run_remote_json_query(
            [
            "gh", "pr", "list",
            "--head", branch,
            "--base", "master",
            "--state", "all",
            "--limit", "20",
            "--json",
            "number,state,isDraft,url,headRefOid,mergeCommit,title,body",
            ],
            "读取交付 PR 列表",
        ) or []
    except release_retry.RetryExhausted as exc:
        _fail(str(exc))
    open_prs = [pr for pr in candidates if pr.get("state") == "OPEN"]
    if open_prs:
        if open_prs[0].get("isDraft"):
            _fail("已存在的 PR 仍为 Draft，请先转为 Ready for review")
        if open_prs[0].get("headRefOid") != head_sha:
            print(
                f"  [复用] PR #{open_prs[0]['number']} 当前 head 尚未同步到目标提交，"
                "后续等待阶段会继续校验"
            )
        return open_prs[0]
    matching = [pr for pr in candidates if pr.get("headRefOid") == head_sha]
    merged_prs = [pr for pr in matching if pr.get("state") == "MERGED"]
    if merged_prs:
        return merged_prs[0]
    closed_prs = [pr for pr in matching if pr.get("state") == "CLOSED"]
    if closed_prs:
        _fail("同一提交对应的 PR 已关闭且未合并，拒绝自动创建重复 PR")
    return None


def _default_pr_title() -> str:
    return _git_text("log", "-1", "--format=%s")


def _default_pr_body() -> str:
    commits = _git_text(
        "log", "--reverse", "--format=- %s", "origin/master..HEAD"
    )
    return (
        "## 变更提交\n\n"
        f"{commits}\n\n"
        "## 自动验证\n\n"
        "- 稳定单元回归\n"
        "- 导入烟测\n"
        "- `git diff --check`\n"
        "- PR Checks（合并前等待通过）\n"
    )


def _normalized_pr_text(value: Any) -> str:
    """Normalize GitHub-returned Markdown without hiding meaningful changes."""
    return str(value or "").replace("\r\n", "\n").rstrip()


def _pr_metadata_matches(
    pr: dict[str, Any],
    *,
    title: str,
    body: str,
) -> bool:
    return (
        str(pr.get("title") or "").strip() == title.strip()
        and _normalized_pr_text(pr.get("body")) == _normalized_pr_text(body)
    )


def _sync_open_pr_metadata(
    pr: dict[str, Any],
    *,
    title: str,
    body: str,
    expected_head_sha: str,
) -> dict[str, Any]:
    """Refresh reused PR metadata and return a freshly verified PR snapshot."""
    number = int(pr["number"])
    if pr.get("state") != "OPEN":
        return pr

    if not _pr_metadata_matches(pr, title=title, body=body):
        _run_external(
            [
                "gh",
                "pr",
                "edit",
                str(number),
                "--title",
                title,
                "--body",
                body,
            ],
            f"刷新 PR #{number} 标题和正文",
            timeout=GITHUB_WRITE_TIMEOUT_SECONDS,
        )
        print(f"  [更新] PR #{number} 标题和正文已按当前分支刷新")
    else:
        print(f"  [跳过] PR #{number} 标题和正文已是最新")

    refreshed = _pr_view(number)
    if refreshed.get("state") != "OPEN":
        _fail(f"刷新 PR #{number} 后状态不再是 OPEN")
    if not _pr_metadata_matches(refreshed, title=title, body=body):
        _fail(f"刷新 PR #{number} 后标题或正文校验失败")
    if refreshed.get("headRefOid") != expected_head_sha:
        print(
            f"  [等待] PR #{number} head 尚未同步到目标提交，"
            "PR Checks 阶段将继续校验"
        )
    return refreshed


def _push_and_create_pr(
    branch: str,
    head_sha: str,
    *,
    title: str | None = None,
) -> dict[str, Any]:
    _run_external(
        ["git", "push", "-u", "origin", branch],
        f"推送分支 {branch}",
        postcondition=lambda: _remote_ref(
            "origin", f"refs/heads/{branch}"
        ) == head_sha,
    )
    desired_title = title or _default_pr_title()
    desired_body = _default_pr_body()
    pr = _find_delivery_pr(branch, head_sha)
    if pr is not None:
        pr = _sync_open_pr_metadata(
            pr,
            title=desired_title,
            body=desired_body,
            expected_head_sha=head_sha,
        )
        print(f"  [复用] PR #{pr['number']}: {pr['url']}")
        return pr

    create_args = [
        "gh", "pr", "create",
        "--base", "master",
        "--head", branch,
        "--title", desired_title,
        "--body", desired_body,
    ]
    create_result: subprocess.CompletedProcess[str] | None = None
    total_attempts = len(release_retry.RETRY_DELAYS) + 1
    for attempt in range(1, total_attempts + 1):
        create_result = _run_remote_attempt(
            create_args,
            "创建交付 PR",
            attempt=attempt,
            timeout=GITHUB_WRITE_TIMEOUT_SECONDS,
            check=False,
            capture_output=True,
        )
        if create_result.returncode == 0:
            break
        existing = _find_delivery_pr(branch, head_sha)
        if existing is not None:
            return _sync_open_pr_metadata(
                existing,
                title=desired_title,
                body=desired_body,
                expected_head_sha=head_sha,
            )
        if (
            attempt < total_attempts
            and release_retry.is_retryable_cli_failure(create_result)
        ):
            delay = release_retry.RETRY_DELAYS[attempt - 1]
            print(
                "  [重试] GitHub 暂未接受创建 PR 请求，准备第 "
                f"{attempt}/{len(release_retry.RETRY_DELAYS)} 次重试"
                f"（{delay}s 后）"
            )
            time.sleep(delay)
            continue
        break
    if create_result is None or create_result.returncode != 0:
        detail = str((create_result.stderr or create_result.stdout or "未知错误")).strip()
        _fail(f"PR 创建失败：{detail}")
    print(f"  [OK] PR 已创建: {create_result.stdout.strip()}")
    pr = _find_delivery_pr(branch, head_sha)
    if pr is None:
        _fail("PR 创建后无法读取其状态")
    return pr


def _pr_view(number: int) -> dict[str, Any]:
    try:
        data = _run_remote_json_query(
            [
            "gh", "pr", "view", str(number),
            "--json",
            "number,state,isDraft,url,headRefName,headRefOid,baseRefName,mergeable,mergeStateStatus,statusCheckRollup,mergeCommit,title,body",
            ],
            f"读取 PR #{number} 状态",
        )
    except release_retry.RetryExhausted as exc:
        _fail(str(exc))
    # baseRefOid is a GraphQL field but is not a gh pr view JSON field (including
    # gh 2.46). Read it through REST without dropping the base-change gate.
    # Cross-check both snapshots so a concurrent push/retarget cannot combine
    # checks for one head with the base identity of another.
    snapshot = _run_remote_json_query(
        ["gh", "api", "--method", "GET", f"repos/{{owner}}/{{repo}}/pulls/{number}"],
        f"读取 PR #{number} head/base 身份",
    )
    if not isinstance(data, dict) or not isinstance(snapshot, dict):
        _fail(f"PR #{number} 身份响应无效")
    head = snapshot.get("head") or {}
    base = snapshot.get("base") or {}
    api_state = "MERGED" if snapshot.get("merged") else str(snapshot.get("state") or "").upper()
    if (not isinstance(head, dict) or not isinstance(base, dict)
            or data.get("number") != number or snapshot.get("number") != number
            or data.get("headRefOid") != head.get("sha")
            or data.get("baseRefName") != base.get("ref")
            or data.get("state") != api_state
            or not re.fullmatch(r"[0-9a-f]{40}", str(head.get("sha") or ""))
            or not re.fullmatch(r"[0-9a-f]{40}", str(base.get("sha") or ""))):
        _fail(f"PR #{number} head/base 身份在读取期间变化或缺失；停止交付")
    return data | {"baseRefOid": base["sha"]}


def _check_rollup_state(rollup: list[dict[str, Any]]) -> tuple[str, str]:
    if not rollup:
        return "pending", "等待 PR Checks 创建"
    pending: list[str] = []
    failures: list[str] = []
    for check in rollup:
        name = str(check.get("name") or check.get("context") or "未命名检查")
        typename = check.get("__typename")
        if typename == "StatusContext":
            state = str(check.get("state") or "").upper()
            if state == "SUCCESS":
                continue
            if state in ("ERROR", "FAILURE"):
                failures.append(name)
            else:
                pending.append(name)
            continue
        status = str(check.get("status") or "").upper()
        conclusion = str(check.get("conclusion") or "").upper()
        if status != "COMPLETED":
            pending.append(name)
        elif conclusion in FAILURE_CONCLUSIONS or conclusion not in SUCCESS_CONCLUSIONS:
            failures.append(name)
    if failures:
        return "failed", "、".join(failures)
    if pending:
        return "pending", "、".join(pending)
    return "success", "全部检查通过"


def _pull_request_run_state_for_head(
    branch: str,
    head_sha: str,
) -> tuple[str, str] | None:
    """Read pull_request workflow runs when PR check rollup is stale."""
    if not branch or not head_sha:
        return None
    try:
        runs = _run_remote_json_query(
            [
                "gh", "run", "list",
                "--branch", branch,
                "--event", "pull_request",
                "--limit", "20",
                "--json",
                "databaseId,workflowName,status,conclusion,headSha,url",
            ],
            f"读取分支 {branch} 的 GitHub Actions 状态",
        ) or []
    except release_retry.RetryExhausted as exc:
        _fail(str(exc))
    matching = [run for run in runs if run.get("headSha") == head_sha]
    if not matching:
        return None
    pending = [
        str(run.get("workflowName") or run.get("databaseId") or "未命名工作流")
        for run in matching
        if str(run.get("status") or "").lower() != "completed"
    ]
    if pending:
        return "pending", "、".join(pending)
    failures = [
        str(run.get("workflowName") or run.get("databaseId") or "未命名工作流")
        for run in matching
        if str(run.get("conclusion") or "").lower() != "success"
    ]
    if failures:
        return "failed", "、".join(failures)
    return "success", "GitHub Actions run 已成功"


def wait_for_pr_checks(
    number: int,
    *,
    timeout: int = DEFAULT_CHECK_TIMEOUT,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    check_startup_timeout: int = DEFAULT_CHECK_STARTUP_TIMEOUT,
    expected_head_sha: str = "",
) -> dict[str, Any]:
    """Wait until every reported PR check succeeds and the PR is clean."""
    started = time.monotonic()
    deadline = started + max(1, timeout)
    startup_deadline = started + max(1, min(check_startup_timeout, timeout))
    while True:
        now = time.monotonic()
        pr = _pr_view(number)
        if pr.get("state") == "MERGED":
            return pr
        if pr.get("state") != "OPEN":
            _fail(f"PR #{number} 不再处于可交付状态：{pr.get('state')}")
        if pr.get("isDraft"):
            _fail(f"PR #{number} 仍为 Draft")
        if expected_head_sha and pr.get("headRefOid") != expected_head_sha:
            if now >= startup_deadline:
                _fail(
                    f"PR #{number} head 未同步到目标提交 {expected_head_sha[:12]}，"
                    f"当前为 {str(pr.get('headRefOid') or '')[:12]}"
                )
            detail = "等待 PR head 同步到最新推送"
            if now >= deadline:
                _fail(f"等待 PR #{number} 检查超时：{detail}")
            elapsed = int(now - started)
            print(f"  [等待] PR #{number}: {detail}（已等待 {elapsed}s）")
            time.sleep(max(1, poll_interval))
            continue
        rollup = pr.get("statusCheckRollup") or []
        check_state, detail = _check_rollup_state(rollup)
        if check_state == "failed":
            _fail(f"PR #{number} 检查失败：{detail}")
        if pr.get("mergeable") == "CONFLICTING":
            _fail(f"PR #{number} 存在合并冲突")
        run_state = None
        if expected_head_sha:
            run_state = _pull_request_run_state_for_head(
                str(pr.get("headRefName") or ""), expected_head_sha,
            )
        if run_state is not None:
            run_check_state, run_detail = run_state
            if run_check_state == "failed":
                _fail(f"PR #{number} GitHub Actions 失败：{run_detail}")
            if (
                run_check_state == "success"
                and pr.get("mergeable") == "MERGEABLE"
            ):
                print(
                    f"  [OK] PR #{number} GitHub Actions 已成功且可合并"
                )
                return pr
            if run_check_state == "pending":
                detail = run_detail
        if not rollup and now >= startup_deadline:
            _fail(
                f"PR #{number} 未发现任何 PR Checks，可能是 GitHub Actions 未触发"
                "或 workflow 配置/权限异常；请先检查 Actions 页面，避免继续空等"
            )
        if check_state == "success":
            if (
                pr.get("mergeable") == "MERGEABLE"
                and pr.get("mergeStateStatus") == "CLEAN"
            ):
                print(f"  [OK] PR #{number} 检查通过且可合并")
                return pr
            _fail(
                f"PR #{number} 检查通过但合并状态为 "
                f"{pr.get('mergeable')}/{pr.get('mergeStateStatus')}"
            )
        if now >= deadline:
            _fail(f"等待 PR #{number} 检查超时：{detail}")
        elapsed = int(now - started)
        print(f"  [等待] PR #{number}: {detail}（已等待 {elapsed}s）")
        time.sleep(max(1, poll_interval))


def _merge_pr(pr: dict[str, Any]) -> dict[str, Any]:
    number = int(pr["number"])
    current = _pr_view(number)
    if current.get("state") != "MERGED":
        _run_external(
            ["gh", "pr", "merge", str(number), "--squash"],
            f"合并 PR #{number}",
            postcondition=lambda: _pr_view(number).get("state") == "MERGED",
            timeout=GITHUB_WRITE_TIMEOUT_SECONDS,
        )
        current = _pr_view(number)
    if current.get("state") != "MERGED":
        _fail(f"PR #{number} 合并命令完成后状态仍不是 MERGED")
    merge_commit = (current.get("mergeCommit") or {}).get("oid")
    if not merge_commit:
        _fail(f"PR #{number} 缺少合并提交信息")
    print(f"  [OK] PR #{number} 已合并: {merge_commit[:12]}")
    return current


def _update_local_master(expected_sha: str) -> bool:
    """Update local master and report whether it is checked out elsewhere."""
    master_worktree = _worktree_for_branch("master")
    if master_worktree is not None:
        _assert_clean_worktree(master_worktree, "本地 master 工作区")
        _run_external(
            ["git", "merge", "--ff-only", "origin/master"],
            "快进本地 master",
            cwd=master_worktree,
        )
    else:
        _run(["git", "branch", "-f", "master", "origin/master"])
    if _git_text("rev-parse", "master") != expected_sha:
        _fail("本地 master 未能快进到合并提交")
    return master_worktree is not None


def synchronize_merged_delivery(
    merge_sha: str,
    *,
    origin_already_fetched: bool = False,
) -> dict[str, str]:
    """Synchronize one merged commit to both masters without branch cleanup."""
    _assert_delivery_worktrees_clean("PR 合并后当前工作区")
    if not origin_already_fetched:
        _run_external(["git", "fetch", "origin"], "拉取 GitHub 合并结果")
    origin_master = _remote_ref("origin", "refs/heads/master")
    if origin_master != merge_sha:
        _fail("GitHub master 与 PR 合并提交不一致，拒绝同步和清理")

    gitee_master = _push_gitee_master(merge_sha)
    if gitee_master != merge_sha:
        _fail("Gitee master 与 GitHub master 不一致，拒绝清理分支")

    master_checked_out_elsewhere = _update_local_master(merge_sha)
    _assert_delivery_worktrees_clean("双远端同步后当前工作区")
    print("  [OK] GitHub/Gitee master 已同步，本地 master 已更新")
    return {
        "merge_sha": merge_sha,
        "origin_master": origin_master,
        "gitee_master": gitee_master,
        "master_checked_out_elsewhere": str(master_checked_out_elsewhere).lower(),
    }


def cleanup_delivered_branch(branch: str, merge_sha: str) -> None:
    """Remove a delivered topic branch only after its merge remains reachable."""
    _assert_delivery_worktrees_clean("分支清理前当前工作区")
    origin_master = _remote_ref("origin", "refs/heads/master")
    gitee_master = _remote_ref("gitee", "refs/heads/master")
    if not origin_master or origin_master != gitee_master:
        _fail("分支清理前 GitHub/Gitee master 不一致")
    if merge_sha != origin_master and not _is_ancestor(merge_sha, origin_master):
        _fail("分支清理前发布合并提交已不在当前 master 历史中")

    master_checked_out_elsewhere = _worktree_for_branch("master") is not None
    if _remote_branch_exists("origin", branch):
        _run_external(
            ["git", "push", "origin", "--delete", branch],
            f"删除 GitHub 分支 {branch}",
            postcondition=lambda: not _remote_branch_exists("origin", branch),
        )
    if _current_branch() == branch:
        if master_checked_out_elsewhere:
            _run(["git", "switch", "--detach", "origin/master"])
        else:
            _run(["git", "switch", "master"])
    if _local_branch_exists(branch):
        _run(["git", "branch", "-D", branch])

    if _remote_branch_exists("origin", branch) or _local_branch_exists(branch):
        _fail("交付分支清理后仍然存在")
    print("  [OK] 已在正式发布验收后清理交付分支")


def finalize_delivery(branch: str, merge_sha: str) -> dict[str, str]:
    """Sync both masters, then remove only the delivered topic branch."""
    result = synchronize_merged_delivery(merge_sha)
    cleanup_delivered_branch(branch, merge_sha)
    return result


def deliver(
    branch: str,
    *,
    execute: bool = False,
    authorization: str = "",
    title: str | None = None,
    run_local_tests: bool = True,
    timeout: int = DEFAULT_CHECK_TIMEOUT,
    poll_interval: int = DEFAULT_POLL_INTERVAL,
) -> dict[str, Any]:
    """Preview or execute the complete ordinary-PR delivery chain."""
    branch = validate_branch_name(branch)
    if execute:
        validate_authorization(branch, authorization)

    head_sha = _git_text("rev-parse", branch)
    existing_pr = _find_delivery_pr(branch, head_sha)
    if existing_pr and existing_pr.get("state") == "MERGED":
        if not execute:
            print(f"[预览] PR #{existing_pr['number']} 已合并，执行模式将完成同步和清理")
            return {"mode": "preview", "pr": existing_pr}
        merge_sha = (existing_pr.get("mergeCommit") or {}).get("oid")
        if not merge_sha:
            merge_sha = (_pr_view(int(existing_pr["number"])).get("mergeCommit") or {}).get("oid")
        if not merge_sha:
            _fail("已合并 PR 缺少合并提交信息")
        result = finalize_delivery(branch, merge_sha)
        return {"mode": "execute", "pr": existing_pr, **result}

    gate = (
        preflight(branch)
        if run_local_tests
        else preflight(branch, run_tests=False)
    )
    if not execute:
        print("\n[预览] 本地门禁通过；未 push、未创建 PR、未合并、未清理")
        print(f"  执行授权: {expected_authorization(branch)}")
        return {"mode": "preview", "gate": gate}

    print("\n>>> 推送并创建/复用 PR")
    pr = _push_and_create_pr(branch, gate["head_sha"], title=title)
    pr = wait_for_pr_checks(
        int(pr["number"]),
        timeout=timeout,
        poll_interval=poll_interval,
        expected_head_sha=gate["head_sha"],
    )
    merged = _merge_pr(pr)
    merge_sha = (merged.get("mergeCommit") or {}).get("oid")
    result = finalize_delivery(branch, merge_sha)
    return {"mode": "execute", "pr": merged, **result}


def main(argv: list[str] | None = None) -> int:
    _configure_output_streams()
    parser = argparse.ArgumentParser(description="普通 PR 一次授权交付")
    parser.add_argument("--branch", help="codex/<task>；默认使用当前分支")
    parser.add_argument("--title", help="新建 PR 时使用的标题；默认取最新提交标题")
    parser.add_argument("--execute", action="store_true", help="执行外部写操作；默认仅预览")
    parser.add_argument("--authorization", default="", help="精确授权文本")
    parser.add_argument("--timeout", type=int, default=DEFAULT_CHECK_TIMEOUT)
    parser.add_argument("--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL)
    args = parser.parse_args(argv)

    branch = args.branch or _current_branch()
    try:
        result = deliver(
            branch,
            execute=args.execute,
            authorization=args.authorization,
            title=args.title,
            timeout=args.timeout,
            poll_interval=args.poll_interval,
        )
    except (PRDeliveryError, subprocess.CalledProcessError) as error:
        print(f"\n[失败] {error}", file=sys.stderr)
        return 1

    if result.get("mode") == "execute":
        print(f"\n[OK] 一键交付完成: {result.get('merge_sha', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
