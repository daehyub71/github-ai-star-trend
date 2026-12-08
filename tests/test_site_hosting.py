"""사이트 호스팅 (Cloudflare → Vercel 복귀, 결정 74 — 결정 73 대체).

옛 주소(workers.dev)가 코드·README 에 남아 있으면 안 된다. 새 주소는 한 곳에서만 쓴다.
"""

from pathlib import Path

from startrend.stages import blog, notion

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://github-ai-star-trend.vercel.app"


def test_site_hosting_blog_site_url_is_vercel() -> None:
    assert blog.SITE_URL == SITE


def test_site_hosting_notion_site_url_is_vercel() -> None:
    assert notion.SITE_URL == SITE


def test_site_hosting_readme_points_to_vercel() -> None:
    for name in ("README.md", "README_KO.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "workers.dev" not in text, name
        assert SITE in text, name
