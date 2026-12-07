"""gh 2.46 JSON compatibility and coherent PR identity regression."""
from copy import deepcopy
import importlib.util
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("gh_compat_pr_delivery", ROOT / "scripts/pr_delivery.py")
assert SPEC and SPEC.loader
delivery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(delivery)
HEAD, BASE = "a" * 40, "b" * 40
# Exact fields requested from gh 2.46's advertised JSON vocabulary.
FIELDS_246 = set("number,state,isDraft,url,headRefName,headRefOid,baseRefName,mergeable,mergeStateStatus,statusCheckRollup,mergeCommit,title,body".split(","))


def _view():
    return {"number": 111, "state": "OPEN", "headRefOid": HEAD,
            "baseRefName": "master", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}]}


def _rest():
    return {"number": 111, "state": "open", "merged": False,
            "head": {"sha": HEAD}, "base": {"ref": "master", "sha": BASE}}


def test_gh246_fields_and_rest_get_preserve_base_gate_and_checks():
    view, snapshot, commands = _view(), _rest(), []

    def query(args, label):
        commands.append(args)
        if args[:3] == ["gh", "pr", "view"]:
            fields = set(args[args.index("--json") + 1].split(","))
            assert fields <= FIELDS_246, "gh 2.46 rejects unsupported JSON fields"
            assert "baseRefOid" not in fields
            return deepcopy(view)
        assert args == ["gh", "api", "--method", "GET", "repos/{owner}/{repo}/pulls/111"]
        return deepcopy(snapshot)

    with patch.object(delivery, "_run_remote_json_query", side_effect=query):
        result = delivery._pr_view(111)
    assert result == view | {"baseRefOid": BASE}
    assert len(commands) == 2


def test_pr_identity_races_and_missing_base_cannot_pass_confirmation():
    for field, value in (("head", {"sha": "c" * 40}), ("base", {"ref": "other", "sha": BASE}),
                         ("base", {"ref": "master"}), ("base", []), ("state", "closed"),
                         ("number", 112)):
        rest = _rest() | {field: value}
        with patch.object(delivery, "_run_remote_json_query", side_effect=[_view(), rest]):
            try:
                delivery._pr_view(111)
            except delivery.PRDeliveryError:
                pass
            else:
                raise AssertionError(f"Incoherent identity accepted: {field}")


def test_missing_rest_response_never_silently_disables_base_gate():
    with patch.object(delivery, "_run_remote_json_query", side_effect=[_view(), None]):
        try:
            delivery._pr_view(111)
        except delivery.PRDeliveryError:
            pass
        else:
            raise AssertionError("Missing REST identity accepted")


def test_merged_pr_rest_state_is_normalized_without_losing_merge_commit():
    view = _view() | {"state": "MERGED", "mergeCommit": {"oid": "c" * 40}}
    rest = _rest() | {"state": "closed", "merged": True}
    with patch.object(delivery, "_run_remote_json_query", side_effect=[view, rest]):
        result = delivery._pr_view(111)
    assert result["state"] == "MERGED" and result["baseRefOid"] == BASE
    assert result["mergeCommit"] == view["mergeCommit"]
