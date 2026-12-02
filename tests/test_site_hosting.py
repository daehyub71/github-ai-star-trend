"""사이트 호스팅 이전 (Vercel → Cloudflare Workers Static Assets, 결정 73).

옛 주소(vercel.app)가 코드·README 에 남아 있으면 안 된다. 새 주소는 한 곳에서만 쓴다.
"""

from pathlib import Path

from startrend.stages import blog, notion

ROOT = Path(__file__).resolve().parents[1]
NEW_SITE = "https://github-ai-star-trend.50vibelog.workers.dev"


def test_site_hosting_blog_site_url_is_workers_dev() -> None:
    assert blog.SITE_URL == NEW_SITE


def test_site_hosting_notion_site_url_is_workers_dev() -> None:
    assert notion.SITE_URL == NEW_SITE


def test_site_hosting_readme_points_to_workers_dev() -> None:
    for name in ("README.md", "README_KO.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "vercel.app" not in text, name
        assert NEW_SITE in text, name
