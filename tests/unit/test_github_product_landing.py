"""Static contracts for the repository-native GitHub Pages landing page."""
from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "docs"
INDEX_PATH = DOCS_DIR / "index.html"
CSS_PATH = DOCS_DIR / "site.css"
README_PATH = ROOT / "README.md"
PRODUCT_HOME_URL = "https://yaoyouzhong.github.io/boss-resume-filter/"
USER_GUIDE_PATH = DOCS_DIR / "BOSS招聘系统操作说明-图文版.md"
USER_GUIDE_LINK = "docs/BOSS招聘系统操作说明-图文版.md"
USER_GUIDE_GITHUB_URL = (
    "https://github.com/yaoyouzhong/boss-resume-filter/blob/master/docs/"
    "BOSS%E6%8B%9B%E8%81%98%E7%B3%BB%E7%BB%9F%E6%93%8D%E4%BD%9C%E8%AF%B4%E6%98%8E-"
    "%E5%9B%BE%E6%96%87%E7%89%88.md"
)


class _LandingParser(HTMLParser):
    """Collect the small set of HTML attributes covered by landing-page tests."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.tags.append((tag, {key: value or "" for key, value in attrs}))


def _parse_landing() -> tuple[str, _LandingParser]:
    html = INDEX_PATH.read_text(encoding="utf-8")
    parser = _LandingParser()
    parser.feed(html)
    return html, parser


def test_github_product_landing_has_complete_local_assets_and_navigation() -> None:
    html, parser = _parse_landing()
    assert '<meta charset="utf-8">' in html.lower()
    assert not any(tag == "script" for tag, _attrs in parser.tags)

    ids = {attrs["id"] for _tag, attrs in parser.tags if attrs.get("id")}
    required_ids = {"main", "top", "demo", "workflow", "capabilities", "privacy", "download"}
    assert required_ids <= ids

    local_references: set[Path] = set()
    for tag, attrs in parser.tags:
        attribute = (
            "src" if tag in {"img", "source"}
            else "poster" if tag == "video"
            else "href" if tag in {"a", "link"} else ""
        )
        value = attrs.get(attribute, "")
        if not value:
            continue
        if value.startswith("#"):
            assert value[1:] in ids
            continue
        parsed = urlparse(value)
        if parsed.scheme or parsed.netloc:
            continue
        local_path = (DOCS_DIR / unquote(parsed.path)).resolve()
        local_path.relative_to(DOCS_DIR.resolve())
        local_references.add(local_path)

    assert local_references
    assert all(path.is_file() for path in local_references)
    assert (DOCS_DIR / ".nojekyll").is_file()


def test_github_product_landing_images_are_accessible_and_aspect_safe() -> None:
    _html, parser = _parse_landing()
    images = [attrs for tag, attrs in parser.tags if tag == "img"]

    assert images
    for attrs in images:
        assert attrs.get("alt", "").strip()
        assert int(attrs["width"]) > 0
        assert int(attrs["height"]) > 0

    css = CSS_PATH.read_text(encoding="utf-8")
    assert "object-fit: contain" in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_landing_links_to_static_tutorial_with_downloadable_sample_resumes() -> None:
    _landing, parser = _parse_landing()
    tutorial = "resume-screening-demo.html"
    assert any(tag == "a" and attrs.get("href") == tutorial for tag, attrs in parser.tags)

    parser = _LandingParser()
    parser.feed((DOCS_DIR / tutorial).read_text(encoding="utf-8"))
    assert not any(tag == "script" for tag, _attrs in parser.tags)
    assert any(
        tag == "link" and attrs.get("rel") == "canonical"
        and attrs.get("href") == f"{PRODUCT_HOME_URL}{tutorial}"
        for tag, attrs in parser.tags
    )

    downloads = [attrs for tag, attrs in parser.tags if tag == "a" and "download" in attrs]
    assert len(downloads) == 3
    assert {attrs["download"] for attrs in downloads} == {
        "林样例-简历.txt", "陈样例-简历.txt", "周样例-简历.txt",
    }
    for attrs in downloads:
        target = urlparse(attrs["href"])
        assert not (target.scheme or target.netloc or target.query)
        file = DOCS_DIR / "assets" / "user-guide" / attrs["download"]
        assert (DOCS_DIR / unquote(target.path)).resolve() == file.resolve()
        assert file.is_file()


def test_product_overview_has_on_demand_accessible_video_and_download() -> None:
    _html, parser = _parse_landing()
    videos = [attrs for tag, attrs in parser.tags if tag == "video"]
    assert len(videos) == 1
    video = videos[0]
    assert "controls" in video and "playsinline" in video
    assert "autoplay" not in video and "loop" not in video
    assert video.get("preload") == "none"
    assert video.get("aria-label", "").strip()
    assert int(video["width"]) * 9 == int(video["height"]) * 16
    assert (DOCS_DIR / video["poster"]).is_file()

    sources = [attrs for tag, attrs in parser.tags if tag == "source"]
    assert len(sources) == 1
    source = sources[0]
    assert source["type"] == "video/mp4"
    assert (DOCS_DIR / source["src"]).is_file()
    assert any(
        tag == "a" and attrs.get("href") == source["src"] and "download" in attrs
        for tag, attrs in parser.tags
    )
    readme = README_PATH.read_text(encoding="utf-8")
    assert f'{PRODUCT_HOME_URL}#demo' in readme
    assert "[看 56 秒演示](#56-秒了解-boss-简历筛选器)" in readme
    overview = readme.split("## 56 秒了解 BOSS 简历筛选器\n", 1)[1].split("\n## ", 1)[0]
    attachments = re.findall(
        r"(?m)^https://github\.com/user-attachments/assets/[0-9a-f-]{36}$", overview,
    )
    assert len(attachments) == 1, "原生视频地址须单独占一段，GitHub 才能渲染播放器"
    evidence = (DOCS_DIR / "assets" / "product-overview" / "SOURCE.md").read_text(encoding="utf-8")
    assert attachments[0] in evidence
    digest = hashlib.sha256((DOCS_DIR / source["src"]).read_bytes()).hexdigest()
    assert f"SHA256：`{digest}`" in evidence, "替换仓库视频后必须同步核验原生附件"
    assert f'docs/{source["src"]}?raw=1' in readme


def test_github_product_landing_states_product_and_data_boundaries() -> None:
    html, _parser = _parse_landing()

    for required_copy in (
        "合成数据示意",
        "默认本机处理",
        "AI 按需开启",
        "联系前人工确认",
        "一人一项待办",
        "中断后可恢复",
    ):
        assert required_copy in html

    assert "releases/latest" in html
    assert "下载最新版" in html


def test_readme_leads_with_the_product_homepage_entry() -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    first_content_line = next(line for line in readme.splitlines() if line.strip())

    assert PRODUCT_HOME_URL in first_content_line
    assert "进入产品主页" in first_content_line
    assert readme.index(PRODUCT_HOME_URL) < readme.index('<h1 align="center">')
    assert "项目由 yaoyouzhong 主导设计与开发" in readme
    assert "\u59da\u6709\u5fe0" not in readme


def test_github_home_uses_the_illustrated_guide_and_expected_preview_sequence() -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    landing = INDEX_PATH.read_text(encoding="utf-8")
    guide = USER_GUIDE_PATH.read_text(encoding="utf-8")

    assert "GUI%20使用说明.md" not in readme
    assert readme.count(USER_GUIDE_LINK) == 5
    assert f"{USER_GUIDE_LINK}#十四常见问题处理" in readme
    guide_images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", guide)
    assert len(guide_images) >= 10
    assert all(
        (USER_GUIDE_PATH.parent / unquote(urlparse(reference).path)).is_file()
        for reference in guide_images
    )
    assert USER_GUIDE_GITHUB_URL in landing
    assert "blob/master/GUI%20使用说明.md" not in landing

    job_heading = readme.index("### 岗位配置")
    run_heading = readme.index("### 运行控制")
    results_heading = readme.index("### 筛选结果")
    education_heading = readme.index("### 学历核验")
    assert job_heading < run_heading < results_heading < education_heading
    assert "![岗位要求与筛选规则配置](docs/assets/user-guide/02-job-config-full.png)" in readme
    assert "![运行控制与筛选参数](docs/assets/user-guide/04-run-full.png)" in readme
    assert (DOCS_DIR / "assets" / "user-guide" / "02-job-config-full.png").is_file()
    assert (DOCS_DIR / "assets" / "user-guide" / "04-run-full.png").is_file()
