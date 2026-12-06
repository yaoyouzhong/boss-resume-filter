"""Use service digests even when an older gh omits them for a Draft."""
from copy import deepcopy
import json
import subprocess
from unittest.mock import patch

import build
import release_frozen

URL = "https://api.github.com/repos/yaoyouzhong/boss-resume-filter/releases/12345"


def _release():
    return {"id": 12345, "tag_name": "v2.37", "draft": True,
            "assets": [{"id": n, "name": name, "size": 7, "digest": "sha256:" + "a" * 64}
                       for n, name in enumerate(build._release_asset_names_for_version('v2.37'), 1)]}


def test_gh246_draft_uses_observed_api_id_and_real_rest_digests():
    document = _release()

    def run(args, **kwargs):
        assert args == ["gh", "api", "--method", "GET", URL]
        assert kwargs['timeout'] == 30
        return subprocess.CompletedProcess(args, 0, json.dumps(document), '')

    with (patch.object(build, '_github_release_view_json', return_value={'apiUrl': URL}) as view,
          patch.object(build.subprocess, 'run', side_effect=run)):
        assets = build._verify_github_release_assets_complete('v2.37')
    view.assert_called_once_with('v2.37', 'apiUrl')
    assert len(assets) == 6 and all(build._asset_digest_sha256(a) == 'a' * 64 for a in assets.values())


def test_rest_missing_digest_is_not_filled_from_local_bytes_or_latest():
    document = _release()
    document['assets'][0].pop('digest')
    with patch.object(build, '_github_release_rest_json', return_value=document):
        assert build._verify_github_release_assets_complete('v2.37') is None


def test_release_rest_identity_and_foreign_locator_are_rejected():
    for url in (URL.replace('boss-resume-filter', 'other'), 'https://other.invalid/releases/12345'):
        with (patch.object(build, '_github_release_view_json', return_value={'apiUrl': url}),
              patch.object(build.subprocess, 'run') as run):
            try:
                build._github_release_rest_json('v2.37')
            except ValueError:
                pass
            else:
                raise AssertionError('Foreign release locator accepted')
            run.assert_not_called()
    for changed in ({'id': 999}, {'tag_name': 'v2.36'}, {'assets': None}):
        with (patch.object(build, '_github_release_view_json', return_value={'apiUrl': URL}),
              patch.object(build.release_retry, 'run_json_query_with_retries', return_value=_release() | changed)):
            try:
                build._github_release_rest_json('v2.37')
            except ValueError:
                pass
            else:
                raise AssertionError('Mismatched release identity accepted')


def test_duplicate_release_asset_names_are_not_collapsed_into_success():
    document = _release()
    document['assets'].append(deepcopy(document['assets'][0]))
    with patch.object(build, '_github_release_rest_json', return_value=document):
        try:
            build._get_github_release_assets('v2.37')
        except ValueError:
            pass
        else:
            raise AssertionError('Duplicate service assets accepted')


def test_formal_draft_observer_uses_service_release_id_not_by_tag_endpoint():
    document = _release()
    with (patch.object(build, '_github_release_rest_json', return_value=document) as metadata,
          patch.object(release_frozen, '_run') as command):
        actual = release_frozen._api(None, 'repos/yaoyouzhong/boss-resume-filter/releases/tags/v2.37')
    assert actual == document
    metadata.assert_called_once_with('v2.37')
    command.assert_not_called()
