"""blog 단계 (SPEC FR-16, 결정 36·37·39·59·60) — MockLLM 으로 비용 0.

글 구성(결정 60): 지금 뜨는 저장소의 흐름 개괄 → TOP 10 저장소마다 1. 무엇인가 · 2. 왜 지금 떴나 ·
3. 활용 사례(저장소 하나에 한글 500자 안팎) → 주의할 점 · 한 장 요약.
대표 이미지는 저장소 소셜 미리보기, 없으면 생성 프롬프트.
고정 틀(제목·정보 블록·숫자·링크·글 모음·해시태그)은 코드가 채운다.
형식 검사기가 막는 것: 글 안의 URL·마크다운 기호, 목록 밖 출처, 출처 없는 주장, 입력에 없는 숫자,
합쇼체가 아닌 문장, 순서가 틀린 TOP 목록, 분량.
"""

import copy
import json
import re
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from startrend.budget import BudgetMeter
from startrend.clients.llm import LLMResponse, MockLLM, Usage
from startrend.core import weekfile
from startrend.stages import blog

W = "2026-10-18"

CARD = """---
repo: {name}
repo_id: {i}
week: 2026-10-18
as_of: 2026-10-24
---
# {name}

## ① 3줄 요약
- **무엇인지** — {name} 는 에이전트 도구다.
- **왜 지금 떴나** — 2026-10-20 릴리스 뒤 스타가 몰렸다.
- **어떤 의미인지** — 로컬에서 돌린다.

## ③ 왜 지금 떴나
- 2026-10-20 v1.2 릴리스. [GitHub 릴리스](https://github.com/{name}/releases/tag/v1.2) (확인)
- HN 에서 비교 기준으로 언급됐다. [HN 댓글](https://news.ycombinator.com/item?id={i}00) · \
[{name}](https://github.com/{name}) (확인)

## ④ 무엇인가
에이전트를 로컬에서 돌린다. [README](https://github.com/{name}#readme)

## ⑥ 활용사례
- 작업을 나눠 맡긴다. [HN 댓글](https://news.ycombinator.com/item?id={i}00) (확인)

## ⑦ 한계·리스크
- 이 섹션은 블로그 입력에 넣지 않는다. 비밀문구XYZ

## 근거
- E1 [v1.2 릴리스](https://github.com/{name}/releases/tag/v1.2) — GitHub 릴리스 · 2026-10-20
- E2 [HN 댓글](https://news.ycombinator.com/item?id={i}00) — HN · 2026-10-21
- E3 [README](https://github.com/{name}#readme) — GitHub README
"""


def _e(i: int, name: str, cat: str = "rag", **over: Any) -> dict[str, Any]:
    e = {"id": i, "full_name": name, "category": cat, "type": "도구/라이브러리", "stars_end": 300_000 + i,
         "gain": 69_361 - i, "growth": 0.2234, "start_stars": 8_000, "created": "2026-10-01", "rank": i,
         "description": f"{name} desc", "is_ai": True}
    e.update(over)
    return e


def _src(tmp: Path) -> tuple[Path, Path]:
    site, priv = tmp / "site", tmp / "priv"
    (site / "weeks").mkdir(parents=True)
    (priv / "cards").mkdir(parents=True)
    (priv / "briefings").mkdir()
    (site / "index.json").write_text(json.dumps({
        "weeks": [W], "latest": W, "types": ["도구/라이브러리"],
        "categories": [{"id": "rag", "name": "RAG·검색"}, {"id": "mcp-tools", "name": "MCP 서버·도구"}]},
        ensure_ascii=False), encoding="utf-8")
    week = {"week": W, "week_end": "2026-10-24", "axes": {
        "gain": {"all": [], "ai": [_e(1, "o/a", "mcp-tools"), _e(2, "o/b"), _e(3, "o/c"), _e(5, "o/nocard")]},
        "fresh": {"all": [], "ai": [_e(3, "o/c")]},
        "growth": {"all": [], "ai": [_e(2, "o/b")]},
        "total": {"all": [], "ai": [_e(1, "o/a", "mcp-tools")]}}}
    (site / "weeks" / f"{W}.json").write_text(json.dumps(week, ensure_ascii=False), encoding="utf-8")
    refs = []
    for i, name in ((1, "o/a"), (2, "o/b"), (3, "o/c")):
        slug = name.replace("/", "__")
        (priv / "cards" / f"{slug}.md").write_bytes(CARD.format(name=name, i=i).encode("utf-8"))
        refs.append({"repo_id": i, "full_name": name, "as_of": "2026-10-24", "slug": slug})
    (priv / "cards" / "index.json").write_text(json.dumps(refs), encoding="utf-8")
    (priv / "briefings" / f"{W}.md").write_bytes(
        f"---\nweek: {W}\n---\n# 이번 주 AI 트렌드\n\n로컬 에이전트가 앞섰다.\n".encode())
    return site, priv


@pytest.fixture
def bi(tmp_path: Path) -> blog.BlogInput:
    site, priv = _src(tmp_path)
    return blog.load_input(site, priv, W)


def _part(sentence: str, n: int, sources: list[str]) -> dict[str, Any]:
    return {"text": " ".join([sentence] * n), "sources": sources}


SCENE = ("A two-step explainer laid out left to right. On the left, a small friendly robot sits at a desk "
         "sorting a messy pile of task cards that spill over the edges. On the right, the same cards are "
         "neatly stacked into three trays of different colors, and the robot leans back looking relaxed. "
         "A thin curved "
         "arrow connects the two halves. Place an empty rounded label tag under each half and one above the "
         "trays, keeping plenty of white space around every element so short labels can be added later.")
IDEA = {"teaches": "작업을 나눠 맡기는 흐름", "scene": SCENE,
        "labels": ["어지러운 작업", "나눠 맡기기", "정리된 결과"]}
COVER = {"teaches": "이번 주 별이 몰린 곳", "scene": SCENE, "labels": ["에이전트", "도구", "별"]}
CAUTION = {"teaches": "숫자를 읽을 때 빠지기 쉬운 함정", "scene": SCENE.replace("two-step", "four-panel"),
           "labels": ["별은 관심의 크기", "비율보다 증가량"]}
SUMMARY = {"teaches": "이번 주를 한 장으로", "scene": SCENE.replace("two-step", "one-page"),
           "labels": ["에이전트 도구", "작업 스킬"]}
OVERVIEW = {"teaches": "관심이 옮겨 간 길", "scene": SCENE.replace("two-step", "three-step"),
            "labels": ["도구 묶음", "작업 스킬"]}
TOPPIC = {"teaches": "순위표를 읽는 법", "scene": SCENE.replace("two-step", "podium"),
          "labels": ["남은 곳", "새로 들어온 곳"]}


def _repo(ref: str, name: str) -> dict[str, Any]:
    return {"ref": ref, "subtitle": "릴리스 뒤에 몰린 관심",
            "what": _part(f"{name} 는 에이전트를 로컬에서 돌리는 도구입니다.", 5, [ref]),
            "why_now": _part("10월 20일 릴리스 뒤에 별이 몰렸습니다.", 6, [f"{ref}:E1"]),
            "use_cases": _part("개발자는 이 도구로 작업을 나눠 맡깁니다.", 6, [f"{ref}:E2"]),
            "image": IDEA}


GOOD: dict[str, Any] = {
    "title_points": ["MCP 도구가 1위", "새 저장소 셋", "로컬 에이전트"],
    "intro": "이번 주 GitHub 에서 가장 많은 별을 받은 AI 저장소는 무엇일까요? 숫자와 근거로 따라가 봅니다.",
    "overview": {"heading": "로컬 에이전트가 앞선 한 주", "paras": [
        {"text": "이번 주에는 에이전트를 로컬에서 돌리는 도구가 앞섰습니다.", "sources": ["R1"]},
        {"text": "검색 도구도 함께 올라왔습니다.", "sources": ["R2", "R3"]}]},
    "repos": [_repo("R1", "o/a"), _repo("R2", "o/b"), _repo("R3", "o/c")],
    "cover": COVER,
    "misreadings": [{"claim": "별이 많으면 좋은 도구일까요?",
                     "answer": "관심의 크기일 뿐, 품질은 직접 확인합니다."}] * 3,
    "summary": "이번 주는 로컬 에이전트 도구가 앞섰습니다.",
    "next": "다음 글에서는 다음 주 흐름을 다룹니다.",
    "tags": ["MCP", "로컬 LLM", "에이전트"],
    "caution_image": CAUTION,
    "summary_image": SUMMARY,
    "overview_image": OVERVIEW,
    "top_image": TOPPIC,
}


def _draft(d: dict[str, Any] | None = None) -> blog.BlogDraft:
    return blog.parse_blog(json.dumps(d or GOOD, ensure_ascii=False))


def _with(path: str, value: Any) -> dict[str, Any]:
    """'repos.0.what.text' 같은 경로의 값을 바꾼 GOOD 사본."""
    d = copy.deepcopy(GOOD)
    cur: Any = d
    keys = path.split(".")
    for k in keys[:-1]:
        cur = cur[int(k)] if isinstance(cur, list) else cur[k]
    last = keys[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value
    return d


def test_blog_episode_counts_weeks_from_the_series_start():
    assert blog.episode("2026-10-18") == 1 and blog.episode("2026-11-01") == 3


def test_blog_input_takes_the_top_rising_repos_with_cards(bi):
    assert [r.full_name for r in bi.repos] == ["o/a", "o/b", "o/c"]      # 카드 없는 o/nocard 는 빠진다
    assert [r.ref for r in bi.repos] == ["R1", "R2", "R3"] and bi.repos[0].rank == 1
    a = bi.repos[0]
    assert "GitHub 릴리스 [R1:E1]" in a.card and "HN 댓글 [R1:E2]" in a.card and "o/a [R1]" in a.card
    assert "README [R1:E3]" in a.card and "④ 무엇인가" in a.card and "⑥ 활용사례" in a.card
    assert "https://" not in a.card and "비밀문구XYZ" not in a.card       # ⑦ 등 다른 섹션은 넣지 않는다
    assert bi.sources["R1:E1"] == ("v1.2 릴리스", "https://github.com/o/a/releases/tag/v1.2")
    assert bi.sources["R3"] == ("o/c", "https://github.com/o/c")


def test_blog_user_message_keeps_urls_out_and_marks_data(bi):
    msg = blog.user_message(bi)
    assert "http" not in msg and "<document>" in msg and "<evidence>" in msg
    assert "지금 뜨는 저장소 1위 o/a" in msg and "+69,360" in msg


def test_blog_accepts_a_good_draft(bi):
    assert blog.check_draft(_draft(), bi) == []


@pytest.mark.parametrize("path, value, word", [
    ("repos.0.what.text", "자세한 건 https://x.example 를 봅니다. " * 12, "URL"),
    ("repos.0.what.text", "**굵게** 씁니다. " * 15, "마크다운"),
    ("repos.0.why_now.sources", ["R9"], "R9"),
    ("repos.0.use_cases.sources", [], "출처"),
    ("overview.paras.0.text", "별 12,345개를 받았습니다.", "12345"),
    ("overview.paras.0.text", "이것은 도구다. 좋다. 빠르다. 크다. 작다.", "합쇼체"),
    ("repos.1.ref", "R3", "순서"),
    ("repos.2.what.text", "짧습니다.", "분량"),
    ("repos.0.image.scene", "A robot at a desk, no text.", "프롬프트"),
    ("repos.0.image.labels", [], "라벨"),
    ("cover.labels", ["아주 아주 긴 라벨 이름입니다"], "라벨"),
])
def test_blog_check_rejects(bi, path, value, word):
    errors = blog.check_draft(_draft(_with(path, value)), bi)
    assert errors and any(word in e for e in errors), errors


def test_blog_parse_rejects_wrong_shape():
    with pytest.raises(ValueError):
        blog.parse_blog(json.dumps({**GOOD, "title_points": ["하나", "둘"]}, ensure_ascii=False))
    with pytest.raises(ValueError):
        blog.parse_blog("not json")


IMG = "https://repository-images.githubusercontent.com/1/abc"
NO_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(")        # 그림(![…](…))이 아닌 마크다운 링크


def test_blog_render_follows_the_agreed_layout(bi):
    title, body, res = blog.render(bi, _draft(), published=(), images={"o/a": IMG})
    assert title == "🤖 깃허브 AI 트렌드 주간 동향 1회 🤖 MCP 도구가 1위 · 새 저장소 셋 · 로컬 에이전트"
    assert "「깃허브 AI 트렌드 주간 동향」의 1번째 글입니다." in body
    assert "***깃허브 AI 트렌드 주간 동향 1회 정보***" in body
    assert "⭐ 집계 기간 : 2026년 10월 18일(일) ~ 10월 24일(토), 하루 경계는 UTC 0시(KST 오전 9시)" in body
    order = ["### 이번 주 흐름 — 로컬 에이전트가 앞선 한 주", "### TOP 3 — 지금 뜨는 AI 저장소",
             "### 1위 o/a — 릴리스 뒤에 몰린 관심", "### 3위 o/c", "### 이번 주 숫자를 읽을 때 주의할 점",
             "### 한 장 요약"]
    at = [body.index(h) for h in order]
    assert at == sorted(at)
    assert "1위 o/a — 지난 주 +69,360 스타 · 누적 300,001 · MCP 서버·도구" in body
    # 세 부분 이름은 굵은 글씨 문단(본문과 같은 크기 — 제목 4 는 네이버에서 13 으로 줄었다) · 설명은 다음 문단
    assert "\n**1. 무엇인가**\n\no/a 는" in body and "\n**2. 왜 지금 떴나**\n\n10월 20일" in body
    assert "\n**3. 활용 사례**\n\n개발자는" in body and "####" not in body and "무엇인가 —" not in body
    # 링크도, 문단 끝 출처 괄호도 넣지 않는다 — 네이버에 붙이면 링크는 빠지고 밑줄만 남는다(그림은 그대로)
    assert NO_LINK.search(body) is None and "v1.2 릴리스" not in body and "HN 댓글" not in body
    assert "releases/tag" not in body and "⭐ 쓰는 방식 : 숫자는 코드가, 글 초안은 AI(Claude)가" in body
    assert f"![o/a 대표 이미지]({IMG})" in body and "이미지: o/a 저장소의 소셜 미리보기" in body
    o_b = body[body.index("### 2위 o/b"):body.index("### 3위 o/c")]
    assert ("> 🎨 그림 자리 — 작업을 나눠 맡기는 흐름 · 얹을 라벨: 어지러운 작업 · 나눠 맡기기 · "
            "정리된 결과") in o_b
    assert "```text\nA two-step explainer" in o_b and blog.STYLE in o_b and "![" not in o_b
    assert "> 🎨 대표 이미지 자리 — 이번 주 별이 몰린 곳 · 얹을 라벨: 에이전트 · 도구 · 별" in body
    tags = body.rstrip().splitlines()[-1]
    assert tags.startswith("#깃허브AI트렌드") and "#로컬LLM" in tags and tags.endswith("#50VibeLog")
    # 사이트 주소는 함께 보기에만(결정 56 공개 뒤 2026-10-30 사용자 — 검색 노출은 여전히 안 함)
    see_also = body[body.index("### 함께 보기"):body.index("글 모음")]
    assert "▶ 주간 트렌드 사이트 : https://github-ai-star-trend.50vibelog.workers.dev\n" in see_also
    assert body.count("workers.dev") == 1
    assert res.excluded == ()


def test_blog_collection_lists_published_posts(tmp_path):
    site, priv = _src(tmp_path)
    data = json.loads((site / "weeks" / f"{W}.json").read_text(encoding="utf-8"))
    data["week"], data["week_end"] = "2026-10-25", "2026-10-31"
    (site / "weeks" / "2026-10-25.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    bi2 = blog.load_input(site, priv, "2026-10-25")
    _, body, res = blog.render(bi2, _draft(), published=((1, "첫 글", "https://blog.naver.com/dayhyub/1"),),
                               images={})
    assert "▶ 1회 첫 글 : https://blog.naver.com/dayhyub/1\n" in body and NO_LINK.search(body) is None
    assert "▶ 2회 MCP 도구가 1위 · 새 저장소 셋 · 로컬 에이전트 (이 글)" in body
    assert res.excluded == ()


def test_blog_images_doc_places_found_images_and_prompts(bi):
    doc = blog.images_doc(bi, _draft(), images={"o/a": IMG}, files={"o/a": "img/o__a.png"})
    assert "| 1위 o/a — 릴리스 뒤에 몰린 관심 | img/o__a.png (저장소 소셜 미리보기) |" in doc
    assert "| 2위 o/b — 릴리스 뒤에 몰린 관심 | 생성 프롬프트 2 |" in doc
    assert "### 0. 대표 이미지(글 맨 위)" in doc and "### 2. o/b" in doc and "(대안)" in doc
    assert "- 가르칠 것: 작업을 나눠 맡기는 흐름" in doc
    assert "- 얹을 라벨: 어지러운 작업 · 나눠 맡기기 · 정리된 결과" in doc
    assert doc.count(SCENE) == 4 and blog.STYLE in doc


def _resp(obj: Any) -> LLMResponse:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return LLMResponse(text=text, stop_reason="end_turn", usage=Usage(10_000, 6_000), model="claude-opus-5-5")


def test_blog_run_writes_post_and_retries_once(bi, tmp_path):
    bad = _with("overview.paras.0.text", "이것은 도구다. 좋다. 빠르다. 크다. 작다.")
    llm = MockLLM([_resp(bad), _resp(GOOD)])
    stats = blog.run_blog(blog.BlogWriter(llm), bi, work_dir=tmp_path / "w", today=date(2026, 10, 29),
                          published=(), images={}, files={}, log=lambda m: None)
    assert stats["written"] is True and len(llm.requests) == 2
    assert "합쇼체" in llm.requests[1].user
    out = tmp_path / "w" / W / "blog"
    post = (out / "post.md").read_text(encoding="utf-8")
    assert post.startswith("# 🤖 깃허브 AI 트렌드 주간 동향 1회 🤖")
    assert json.loads((out / "draft.json").read_text(encoding="utf-8"))["title_points"][0] == "MCP 도구가 1위"
    assert json.loads((out / "gate.json").read_text(encoding="utf-8"))["excluded"] == []
    assert "생성 프롬프트" in (out / "images.md").read_text(encoding="utf-8")


def test_blog_run_gives_up_after_two_bad_answers(bi, tmp_path):
    llm = MockLLM([_resp("not json"), _resp("still not json")])
    stats = blog.run_blog(blog.BlogWriter(llm), bi, work_dir=tmp_path / "w", today=date(2026, 10, 29),
                          published=(), images={}, files={}, log=lambda m: None)
    assert stats["written"] is False and stats["error"]
    assert not (tmp_path / "w" / W / "blog" / "post.md").exists()


def test_blog_run_keeps_rejected_answers_for_review(bi, tmp_path):
    # 2026-11-02 — 과금된 답이 형식 검사에 걸린 뒤 재시도가 예산에 막히자 답도 이유도 남지 않았다
    bad = _with("overview.paras.0.text", "이것은 도구다. 좋다. 빠르다. 크다. 작다.")
    llm = MockLLM([_resp(bad), _resp("not json")])
    stats = blog.run_blog(blog.BlogWriter(llm), bi, work_dir=tmp_path / "w", today=date(2026, 11, 2),
                          published=(), images={}, files={}, log=lambda m: None)
    assert stats["written"] is False and stats["rejected"] == 2
    kept = json.loads((tmp_path / "w" / W / "blog" / "rejected.json").read_text(encoding="utf-8"))
    assert [len(a["problems"]) > 0 for a in kept["answers"]] == [True, True]
    assert any("합쇼체" in p for p in kept["answers"][0]["problems"])
    assert kept["answers"][1]["text"] == "not json"
    assert json.loads(kept["answers"][0]["text"])["title_points"] == GOOD["title_points"]


def test_blog_run_stops_at_the_budget(bi, tmp_path):
    meter = BudgetMeter(MockLLM([]), cap_usd=0.0001)
    stats = blog.run_blog(blog.BlogWriter(meter), bi, work_dir=tmp_path / "w", today=date(2026, 10, 29),
                          published=(), images={}, files={}, log=lambda m: None)
    assert stats["stopped"] == "budget" and not (tmp_path / "w" / W / "blog").exists()


def test_blog_dry_run_makes_no_calls(bi):
    llm = MockLLM([])
    est = blog.dry_run(blog.BlogWriter(llm), bi)
    assert llm.requests == [] and est["llm_calls"] == 1 and est["top"] == ["o/a", "o/b", "o/c"]
    lo, hi = est["total_usd"]
    assert 0 < lo < hi


def test_blog_rerender_from_the_saved_draft_costs_nothing(bi, tmp_path):
    # 프롬프트·틀만 고쳤을 때 LLM 을 다시 부르지 않고 저장된 초안으로 다시 그린다
    w = tmp_path / "w"
    blog.run_blog(blog.BlogWriter(MockLLM([_resp(GOOD)])), bi, work_dir=w, today=date(2026, 10, 29),
                  published=(), images={"o/a": IMG}, files={"o/a": "img/o__a.png"}, log=lambda m: None)
    out = w / W / "blog"
    before = (out / "post.md").read_text(encoding="utf-8")
    assert blog.load_draft(out / "draft.json") == _draft()
    (out / "post.md").unlink()
    stats = blog.rerender(bi, work_dir=w, published=(), log=lambda m: None)
    assert stats["written"] is True and (out / "post.md").read_text(encoding="utf-8") == before
    assert "img/o__a.png" in (out / "images.md").read_text(encoding="utf-8")
    # 예전 meta.json 에는 받은 파일 경로가 없었다 — img/ 폴더에서 찾는다
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    del meta["files"]
    (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (out / "img").mkdir()
    (out / "img" / "o__a.jpg").write_bytes(b"x")
    blog.rerender(bi, work_dir=w, published=(), log=lambda m: None)
    assert "img/o__a.jpg (저장소 소셜 미리보기)" in (out / "images.md").read_text(encoding="utf-8")


def test_blog_rerender_needs_a_saved_draft(bi, tmp_path):
    stats = blog.rerender(bi, work_dir=tmp_path / "w", published=(), log=lambda m: None)
    assert stats["written"] is False and "draft.json" in stats["error"]


# --- 순위 변동 (결정 61) — 지난주 AI 탭과 비교 ---

PREV = "2026-10-11"
MOVERS = [{"text": "1위 o/a 는 자리를 지켰지만 증가는 지난주보다 31% 줄었습니다.", "sources": ["R1"]},
          {"text": "지난주 2위 o/d 는 이번 주 4위로 내려앉았습니다.", "sources": ["D1"]}]


def _stars(path: Path, rows: list[tuple[int, str, str, int]]) -> None:
    weekfile.write(path, [weekfile.WeekRow(i, n, date.fromisoformat(c), 50_000, g, False, None)
                          for i, n, c, g in rows])


def _src_moves(tmp: Path) -> tuple[Path, Path]:
    """TOP 3 기준(monkeypatch). 이번 주: 1 o/a(지난주 1위) · 2 o/b(지난주 시작 뒤 생성) ·
    3 o/c(지난주 AI 탭 밖, 주간 스타 +2,028) · 4 o/d(지난주 2위).
    지난주: 1 o/a · 2 o/d · 3 o/x(이번 주 AI 탭에 없음) · 4 o/y."""
    site, priv = _src(tmp)
    wfile = site / "weeks" / f"{W}.json"
    week = json.loads(wfile.read_text(encoding="utf-8"))
    week["axes"]["gain"]["ai"] = [
        _e(1, "o/a", "mcp-tools", prev_rank=1), _e(2, "o/b", gain=50_000, created="2026-10-12"),
        _e(3, "o/c", gain=31_000), _e(4, "o/d", gain=10_000, prev_rank=2)]
    wfile.write_text(json.dumps(week, ensure_ascii=False), encoding="utf-8")
    prev = {"week": PREV, "week_end": "2026-10-17", "axes": {"gain": {"all": [], "ai": [
        _e(1, "o/a", gain=100_000), _e(4, "o/d", gain=40_000, rank=2), _e(9, "o/x", gain=30_000, rank=3),
        _e(8, "o/y", gain=8_000, rank=4)]}}}
    (site / "weeks" / f"{PREV}.json").write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
    _stars(weekfile.week_path(tmp, date(2026, 10, 11)), [(3, "o/c", "2026-10-01", 2_028)])
    _stars(weekfile.week_path(tmp, date(2026, 10, 18)), [(9, "o/x", "2026-01-01", 1_234)])
    return site, priv


@pytest.fixture
def moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> blog.BlogInput:
    monkeypatch.setattr(blog, "TOP_N", 3)
    site, priv = _src_moves(tmp_path)
    return blog.load_input(site, priv, W, data_dir=tmp_path)


@pytest.mark.parametrize("prev, now, mark", [(1, 1, "–"), (13, 9, "▲ 4"), (4, 8, "▼ 4"),
                                             (None, 2, "새로 진입")])
def test_blog_move_mark_matches_the_site(prev, now, mark):
    assert blog.move_mark(prev, now) == mark          # web/lib/rankings.ts 와 같은 표시


@pytest.mark.parametrize("now, prev, out", [(69_361, 231_990, "-70%"), (17_188, 2_028, "8.5배"),
                                            (19_801, 14_990, "+32%"), (5, None, ""), (5, 0, "")])
def test_blog_gain_change_reads_as_percent_or_times(now, prev, out):
    assert blog.gain_change(now, prev) == out


def test_blog_moves_compare_with_last_weeks_ai_tab(moved):
    ch = moved.changes
    assert ch is not None and ch.prev_week == PREV and ch.top == 3
    assert (ch.kept, ch.entered, ch.cutoff) == (1, 2, (30_000, 31_000))
    assert [(m.full_name, m.mark, m.was, m.change) for m in ch.moves] == [
        ("o/a", "–", "1위 · +100,000", "-31%"),
        ("o/b", "새로 진입", "10월 12일 생성", ""),
        ("o/c", "새로 진입", "4위 밖 · +2,028", "15.3배")]
    assert [(d.ref, d.prev_rank, d.full_name, d.prev_gain, d.gain, d.rank) for d in ch.dropped] == [
        ("D1", 2, "o/d", 40_000, 10_000, 4), ("D2", 3, "o/x", 30_000, 1_234, None)]
    assert moved.sources["D1"] == ("o/d", "https://github.com/o/d")
    assert [r.mark for r in moved.repos] == ["–", "새로 진입", "새로 진입"]


def test_blog_moves_need_last_weeks_data(bi):
    assert bi.changes is None and [r.mark for r in bi.repos] == ["", "", ""]


def test_blog_user_message_carries_the_rank_changes(moved):
    msg = blog.user_message(moved)
    assert "http" not in msg
    assert "지난주 TOP 3 중 남은 곳 1 · 새로 들어온 곳 2" in msg
    assert "3위 문턱 지난주 +30,000 → 이번 주 +31,000" in msg
    assert "1위 – o/a — 이번 주 +69,360 · 지난주 1위 · +100,000 · 증가 변화 -31%" in msg
    assert "2위 새로 진입 o/b — 이번 주 +50,000 · 10월 12일 생성\n" in msg
    assert "3위 새로 진입 o/c — 이번 주 +31,000 · 지난주 4위 밖 · +2,028 · 증가 변화 15.3배" in msg
    assert "[D1] 지난주 2위 o/d — 지난주 +40,000 → 이번 주 +10,000 · 증가 변화 -75% · 이번 주 4위" in msg
    assert "[D2] 지난주 3위 o/x — 지난주 +30,000 → 이번 주 +1,234 · 증가 변화 -96%" in msg


def test_blog_check_wants_two_or_three_movers_paragraphs(moved):
    assert any("movers" in e for e in blog.check_draft(_draft(), moved))
    assert any("movers" in e for e in blog.check_draft(_draft({**GOOD, "movers": MOVERS[:1]}), moved))
    assert blog.check_draft(_draft({**GOOD, "movers": MOVERS}), moved) == []
    bad = [{"text": "o/d 는 99% 줄었습니다.", "sources": ["D7"]}, MOVERS[1]]
    errors = blog.check_draft(_draft({**GOOD, "movers": bad}), moved)
    assert any("D7" in e for e in errors) and any("99" in e for e in errors)


def test_blog_render_shows_rank_changes_as_a_table(moved):
    _, body, res = blog.render(moved, _draft({**GOOD, "movers": MOVERS}), published=(), images={})
    assert "⭐ 이 글의 내용 : 이번 주 흐름 한눈에 · 지난주 대비 순위 변동 · TOP 3 저장소" in body
    assert "### TOP 3 — 지금 뜨는 AI 저장소, 지난주와 비교" in body
    assert "⭐ 지난주 TOP 3 중 남은 곳 : 1곳 · 새로 들어온 곳 : 2곳" in body
    assert "⭐ 3위 문턱 : 지난주 +30,000 → 이번 주 +31,000" in body
    assert ("| 순위 | 변동 | 저장소 | 이번 주 | 지난주 |\n|---|---|---|---|---|\n"
            "| 1위 | – | o/a | +69,360 | 1위 · +100,000 |\n") in body
    assert "| 3위 | 새로 진입 | o/c | +31,000 | 4위 밖 · +2,028 |" in body
    assert "지난주보다 31% 줄었습니다.\n" in body and "(o/a)" not in body
    assert "지난주 2위 o/d — +40,000 → +10,000 · 이번 주 4위" in body
    assert "지난주 3위 o/x — +30,000 → +1,234\n" in body and NO_LINK.search(body) is None
    assert "### 1위 – o/a — 릴리스 뒤에 몰린 관심" in body and "### 2위 새로 진입 o/b — " in body
    order = ["### TOP 3", "| 순위 |", "지난주보다 31%", "TOP 3 에서 빠진 저장소", "### 1위 – o/a"]
    at = [body.index(h) for h in order]
    assert at == sorted(at)
    assert "지난 주 +69,360 스타 · 누적" not in body       # 예전 목록 대신 표
    assert res.excluded == ()
    doc = blog.images_doc(moved, _draft({**GOOD, "movers": MOVERS}), images={}, files={})
    assert "| 2위 새로 진입 o/b — 릴리스 뒤에 몰린 관심 | 생성 프롬프트 2 |" in doc


def test_blog_load_draft_reads_drafts_saved_before_movers(tmp_path):
    d = asdict(_draft())
    d.pop("movers")
    (tmp_path / "draft.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    assert blog.load_draft(tmp_path / "draft.json").movers == ()


# --- 사용자가 만든 그림 (결정 62) — gen/<번호> · 0 = 대표 그림, 그 밖은 순위 ---

def _gen(out: Path, *names: str) -> Path:
    (out / "gen").mkdir(parents=True, exist_ok=True)
    for n in names:
        (out / "gen" / n).write_bytes(b"\x89PNG fake")
    return out


def test_blog_generated_images_are_found_by_slot_number(tmp_path):
    out = _gen(tmp_path / "blog", "0.png", "2.JPG", "3.webp", "note.txt", "x.png", "4.bmp")
    assert blog.generated_images(out) == {0: "gen/0.png", 2: "gen/2.JPG", 3: "gen/3.webp"}
    assert blog.generated_images(tmp_path / "none") == {}


def test_blog_render_puts_generated_images_in_their_slots(bi):
    gen = {0: "gen/0.png", 1: "gen/1.png", 2: "gen/2.png"}
    _, body, res = blog.render(bi, _draft(), published=(), images={"o/a": IMG}, gen=gen)
    assert body.startswith("![이번 주 별이 몰린 곳](gen/0.png)\n") and "대표 이미지 자리" not in body
    o_a = body[body.index("### 1위 o/a"):body.index("### 2위 o/b")]
    assert "![작업을 나눠 맡기는 흐름](gen/1.png)" in o_a and IMG not in o_a     # 미리보기보다 먼저
    o_b = body[body.index("### 2위 o/b"):body.index("### 3위 o/c")]
    assert "![작업을 나눠 맡기는 흐름](gen/2.png)" in o_b and "```text" not in o_b
    o_c = body[body.index("### 3위 o/c"):body.index("### 이번 주 숫자")]
    assert "> 🎨 그림 자리" in o_c and "```text" in o_c                         # 아직 없는 자리는 프롬프트
    assert res.excluded == ()                         # 로컬 경로는 게이트를 지난 뒤 코드가 넣는다


def test_blog_images_doc_marks_generated_images(bi):
    doc = blog.images_doc(bi, _draft(), images={"o/a": IMG}, files={"o/a": "img/o__a.png"},
                          gen={0: "gen/0.png", 2: "gen/2.png"})
    assert "| (머리말) | 대표 이미지 — gen/0.png (만든 그림) |" in doc
    assert "| 2위 o/b — 릴리스 뒤에 몰린 관심 | gen/2.png (만든 그림) |" in doc
    assert "| 3위 o/c — 릴리스 뒤에 몰린 관심 | 생성 프롬프트 3 |" in doc
    assert "### 0. 대표 이미지(글 맨 위) — 만든 그림: gen/0.png" in doc
    assert "### 2. o/b — 만든 그림: gen/2.png" in doc


def test_blog_rerender_picks_up_generated_images(bi, tmp_path):
    w = tmp_path / "w"
    blog.run_blog(blog.BlogWriter(MockLLM([_resp(GOOD)])), bi, work_dir=w, today=date(2026, 10, 29),
                  published=(), images={"o/a": IMG}, files={"o/a": "img/o__a.png"}, log=lambda m: None)
    out = _gen(w / W / "blog", "2.png")
    stats = blog.rerender(bi, work_dir=w, published=(), log=lambda m: None)
    # 대표 0 · 3위 · 4 주의할 점 · 5 한 장 요약 · 6 이번 주 흐름 · 7 TOP 순위
    assert stats["generated"] == 1 and stats["prompts"] == 6
    assert "![작업을 나눠 맡기는 흐름](gen/2.png)" in (out / "post.md").read_text(encoding="utf-8")
    assert "gen/2.png (만든 그림)" in (out / "images.md").read_text(encoding="utf-8")


def _between(body: str, start: str, end: str) -> str:
    return body[body.index(start):body.index(end)]


def test_blog_caution_and_summary_get_picture_slots_after_the_top(bi):
    # 2026-10-30 사용자 — 주의할 점 · 한 장 요약에도 그림. 번호는 TOP 다음(TOP 3 → 4 · 5, TOP 10 → 11 · 12)
    assert blog.extra_slots(bi)[:2] == (4, 5)
    _, body, _ = blog.render(bi, _draft(), published=(), images={})
    caution = _between(body, "### 이번 주 숫자를 읽을 때 주의할 점", "### 한 장 요약")
    assert caution.index("> 🎨 그림 자리 — 숫자를 읽을 때 빠지기 쉬운 함정") < caution.index("별이 많으면")
    summary = _between(body, "### 한 장 요약", "### 함께 보기")
    assert summary.index("> 🎨 그림 자리 — 이번 주를 한 장으로") < summary.index(GOOD["summary"])
    assert "four-panel" in caution and "one-page" in summary
    _, body, res = blog.render(bi, _draft(), published=(), images={}, gen={4: "gen/4.png", 5: "gen/5.png"})
    caution = _between(body, "### 이번 주 숫자를 읽을 때 주의할 점", "### 한 장 요약")
    summary = _between(body, "### 한 장 요약", "### 함께 보기")
    assert "![숫자를 읽을 때 빠지기 쉬운 함정](gen/4.png)\n" in caution and "```text" not in caution
    assert "![이번 주를 한 장으로](gen/5.png)\n" in summary and "```text" not in summary
    assert res.excluded == ()


def test_blog_images_doc_lists_caution_and_summary_pictures(bi):
    doc = blog.images_doc(bi, _draft(), images={}, files={}, gen={5: "gen/5.png"})
    assert "| 이번 주 숫자를 읽을 때 주의할 점 | 생성 프롬프트 4 |" in doc
    assert "| 한 장 요약 | gen/5.png (만든 그림) |" in doc
    assert "### 4. 이번 주 숫자를 읽을 때 주의할 점\n" in doc
    assert "### 5. 한 장 요약 — 만든 그림: gen/5.png" in doc
    assert "- 얹을 라벨: 별은 관심의 크기 · 비율보다 증가량" in doc
    assert doc.index("### 3. o/c") < doc.index("### 4. 이번 주 숫자") < doc.index("### 5. 한 장 요약")


def test_blog_checker_and_schema_cover_the_new_pictures(bi):
    assert {"caution_image", "summary_image"} <= set(blog.SCHEMA["required"])
    assert blog.check_draft(_draft(), bi) == []
    errors = blog.check_draft(_draft(_with("caution_image.labels", ["하나"])), bi)
    assert any(e.startswith("caution_image: 라벨은") for e in errors)
    errors = blog.check_draft(_draft(_with("summary_image.scene", "too short")), bi)
    assert any(e.startswith("summary_image: 그림 프롬프트가 짧다") for e in errors)


def test_blog_drafts_saved_before_the_new_pictures_still_render(bi, tmp_path):
    d = asdict(_draft())
    d.pop("caution_image")
    d.pop("summary_image")
    (tmp_path / "draft.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    dr = blog.load_draft(tmp_path / "draft.json")
    assert dr.caution_image is None and dr.summary_image is None
    _, body, _ = blog.render(bi, dr, published=(), images={})
    assert "> 🎨" not in _between(body, "### 이번 주 숫자를 읽을 때 주의할 점", "### 함께 보기")
    assert "| 한 장 요약 |" not in blog.images_doc(bi, dr, images={}, files={})


# --- 이번 주 흐름 · TOP 순위에도 그림 (결정 68) — 내용 소제목마다 그림 하나 ---

OV_HEAD, TOP_HEAD = "### 이번 주 흐름 — 로컬 에이전트가 앞선 한 주", "### TOP 3 — 지금 뜨는 AI 저장소"


def test_blog_overview_and_top_get_picture_slots_after_the_others(bi):
    # 2026-11-04 사용자 — 번호는 주의할 점 · 한 장 요약 다음(TOP 3 → 6 · 7, TOP 10 → 13 · 14).
    # 이미 만든 그림(gen/11 · gen/12)의 번호를 바꾸지 않으려고 뒤에 붙인다
    assert blog.extra_slots(bi) == (4, 5, 6, 7)
    _, body, _ = blog.render(bi, _draft(), published=(), images={})
    ov = _between(body, OV_HEAD, TOP_HEAD)
    assert ov.index("> 🎨 그림 자리 — 관심이 옮겨 간 길") < ov.index("이번 주에는 에이전트를")
    top = _between(body, TOP_HEAD, "### 1위 o/a")
    assert top.index("> 🎨 그림 자리 — 순위표를 읽는 법") < top.index("1위 o/a — 지난 주")
    assert "three-step" in ov and "podium" in top
    _, body, res = blog.render(bi, _draft(), published=(), images={}, gen={6: "gen/6.png", 7: "gen/7.png"})
    ov = _between(body, OV_HEAD, TOP_HEAD)
    top = _between(body, TOP_HEAD, "### 1위 o/a")
    assert f"{OV_HEAD}\n\n![관심이 옮겨 간 길](gen/6.png)\n" in body and "```text" not in ov
    assert f"{TOP_HEAD}\n\n![순위표를 읽는 법](gen/7.png)\n" in body and "```text" not in top
    assert res.excluded == ()


def test_blog_overview_and_top_pictures_follow_the_rank_changes_heading(moved):
    _, body, _ = blog.render(moved, _draft({**GOOD, "movers": MOVERS}), published=(), images={},
                             gen={7: "gen/7.png"})
    head = "### TOP 3 — 지금 뜨는 AI 저장소, 지난주와 비교"
    assert f"{head}\n\n![순위표를 읽는 법](gen/7.png)\n\n⭐ 지난주" in body


def test_blog_images_doc_lists_overview_and_top_pictures_in_reading_order(bi):
    doc = blog.images_doc(bi, _draft(), images={}, files={}, gen={7: "gen/7.png"})
    assert "| 이번 주 흐름 — 로컬 에이전트가 앞선 한 주 | 생성 프롬프트 6 |" in doc
    assert "| TOP 3 — 지금 뜨는 AI 저장소 | gen/7.png (만든 그림) |" in doc
    assert doc.index("| 이번 주 흐름") < doc.index("| TOP 3") < doc.index("| 1위 o/a")
    heads = ["### 0. 대표", "### 6. 이번 주 흐름 — 로컬 에이전트가 앞선 한 주\n",
             "### 7. TOP 3 — 지금 뜨는 AI 저장소 — 만든 그림: gen/7.png", "### 1. o/a", "### 4. 이번 주 숫자"]
    at = [doc.index(h) for h in heads]
    assert at == sorted(at)                           # 그림 만드는 사람은 글 순서대로 따라간다
    assert "- 얹을 라벨: 도구 묶음 · 작업 스킬" in doc


def test_blog_schema_defines_each_repeated_shape_once():
    # 2026-11-04 회귀 — 그림 두 칸을 더하자 API 가 400("The compiled grammar is too large").
    # 같은 모양(그림 6곳 · 주장 5곳)을 매번 펼치지 않고 $defs 에 한 번 두고 $ref 로 가리키면 통과했다
    # (확인 호출, 출력 32토큰)
    text = json.dumps(blog.SCHEMA)
    assert text.count('"teaches": ') == 1 and text.count('"sources": ') == 1     # 속성 정의는 한 번씩
    defs = blog.SCHEMA["$defs"]
    assert set(defs) == {"idea", "claim"} and blog.SCHEMA["properties"]["cover"] == {"$ref": "#/$defs/idea"}
    assert len(text) < 2_500                          # 400 이 난 모양은 3,541자 · 통과한 모양은 1,967자


def test_blog_checker_and_schema_cover_the_overview_and_top_pictures(bi):
    assert {"overview_image", "top_image"} <= set(blog.SCHEMA["required"])
    errors = blog.check_draft(_draft(_with("overview_image.labels", ["하나"])), bi)
    assert any(e.startswith("overview_image: 라벨은") for e in errors)
    errors = blog.check_draft(_draft(_with("top_image.scene", "too short")), bi)
    assert any(e.startswith("top_image: 그림 프롬프트가 짧다") for e in errors)


def test_blog_drafts_saved_before_the_overview_and_top_pictures_still_render(bi, tmp_path):
    d = asdict(_draft())
    d.pop("overview_image")
    d.pop("top_image")
    (tmp_path / "draft.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    dr = blog.load_draft(tmp_path / "draft.json")
    assert dr.overview_image is None and dr.top_image is None
    _, body, _ = blog.render(bi, dr, published=(), images={})
    assert "> 🎨" not in _between(body, OV_HEAD, "### 1위 o/a")
    doc = blog.images_doc(bi, dr, images={}, files={})
    assert "| 이번 주 흐름 — 로컬 에이전트가 앞선 한 주 | — |" in doc and "| TOP 3" not in doc


# --- 지난 회와 같은 내용 빼기 (결정 69) ---

def test_blog_series_intro_is_short_after_the_first_episode(bi):
    # 2026-11-04 사용자 — 연재 소개 3문단은 1회에만
    _, body, _ = blog.render(replace(bi, episode=2), _draft(), published=(), images={})
    head = body[:body.index("***")]
    assert "「깃허브 AI 트렌드 주간 동향」의 2번째 글입니다." in head and "1회 글" in head
    assert "X(옛 트위터)" not in head and "업무에 필요한 것" not in head and GOOD["intro"] in head


def test_blog_previous_told_reads_last_weeks_draft(bi, tmp_path):
    w = tmp_path / "w"
    blog.run_blog(blog.BlogWriter(MockLLM([_resp(GOOD)])), bi, work_dir=w, today=date(2026, 10, 29),
                  published=(), images={}, files={}, log=lambda m: None)
    told = blog.previous_told(w, "2026-10-25")
    assert set(told) == {"o/a", "o/b", "o/c"}
    assert told["o/a"] == tuple(GOOD["repos"][0][k]["text"] for k in ("what", "why_now", "use_cases"))
    assert blog.previous_told(w, W) == {} and blog.previous_told(tmp_path / "none", "2026-10-25") == {}


TOLD = ("지난 회에 소개한 내용입니다. 별 1,234개를 받았습니다.", "지난 회의 계기입니다.",
        "지난 회의 사례입니다.")


def test_blog_user_message_sends_last_weeks_text_for_repeat_repos(tmp_path):
    site, priv = _src(tmp_path)
    again = blog.load_input(site, priv, W, told={"o/a": TOLD})
    assert again.repos[0].told == TOLD and again.repos[1].told == ()
    msg = blog.user_message(again)
    a, rest = msg[msg.index("[R1] o/a"):msg.index("[R2] o/b")], msg[msg.index("[R2] o/b"):]
    assert "지난 회에 소개한 내용입니다." in a and "do not repeat" in a and "지난 회" not in rest
    assert blog.check_draft(_draft(), again) == []
    # 지난 회 글의 숫자는 이번 주 글에 쓸 수 있는 숫자가 아니다(FR-6.5)
    bad = _with("repos.0.what.text", GOOD["repos"][0]["what"]["text"] + " 별 1,234개를 받았습니다.")
    assert any("1234" in e for e in blog.check_draft(_draft(bad), again))
    assert blog.dry_run(blog.BlogWriter(MockLLM([])), again)["told"] == ["o/a"]


def test_blog_repeated_finds_spans_copied_from_last_week():
    assert blog.repeated("ㄱ" * 29 + " 끝", "앞 " + "ㄱ" * 29) == ""            # 29자 — 통과
    assert blog.repeated("앞" + "ㄱ" * 30, "ㄱ" * 30 + " 뒤") == "ㄱ" * 30
    assert blog.repeated("가나  다라 " * 8, "가나 다라 " * 8) != ""              # 띄어쓰기 차이는 무시


def test_blog_checker_rejects_text_repeated_from_last_week(tmp_path):
    site, priv = _src(tmp_path)
    old = GOOD["repos"][0]["use_cases"]["text"]
    again = blog.load_input(site, priv, W, told={"o/a": ("다른 글입니다.", "다른 글입니다.", old)})
    errors = blog.check_draft(_draft(), again)
    assert any(e.startswith("R1 활용 사례: 지난 회 글과 같은 구간") for e in errors), errors
    assert not any(e.startswith(("R2", "R3")) for e in errors)


def test_blog_recap_sentence_may_match_last_weeks_recap(tmp_path):
    # 2026-11-09 자동 실행 — 3주 연속 TOP 인 저장소는 지난 회 글도 "지난 회에 소개한 …" 문장으로 시작해
    # 프롬프트대로 쓴 첫 문장이 30자 넘게 겹쳤다(형식 검사 두 번 실패, $1.50 · 초안 없음)
    site, priv = _src(tmp_path)
    recap = "o/a 는 지난 회에 소개한 리버스 엔지니어링 도구입니다."
    more = "이번에는 설치 명령 하나로 에이전트 다섯 곳에 서버를 등록하는 과정을 살펴봅니다."
    told = (f"{recap} {more}", "다른 글입니다.", "다른 글입니다.")
    again = blog.load_input(site, priv, W, told={"o/a": told})
    ok = _with("repos.0.what.text", f"{recap} {GOOD['repos'][0]['what']['text']}")
    assert not any(e.startswith("R1 무엇인가") for e in blog.check_draft(_draft(ok), again))
    copied = _with("repos.0.what.text", f"{recap} {more} {GOOD['repos'][0]['what']['text']}")
    errors = blog.check_draft(_draft(copied), again)
    assert any(e.startswith("R1 무엇인가: 지난 회 글과 같은 구간") for e in errors), errors


def test_blog_parse_turns_middle_dots_in_labels_into_spaces(bi):
    # 2026-11-09 자동 실행 — 과금된 둘째 답이 라벨 가운뎃점 두 개로만 버려졌다. 받을 때 고친다
    d = _draft(_with("repos.1.image.labels", ["웹·데스크톱·모바일", "스펙 · 티켓"]))
    assert d.repos[1].image.labels == ("웹 데스크톱 모바일", "스펙 티켓")
    assert blog.check_draft(d, bi) == []


def test_blog_repeat_repos_may_be_shorter(tmp_path):
    # 새 사실만 쓰면 짧아질 수 있다 — 하한 200자(처음 소개하는 저장소는 350자)
    site, priv = _src(tmp_path)
    short = _draft(_with("repos.0.what.text", "지난 회에 소개한 도구를 다시 짧게 부릅니다."))
    first = blog.load_input(site, priv, W)
    again = blog.load_input(site, priv, W, told={"o/a": TOLD})
    assert any(e.startswith("R1 분량") for e in blog.check_draft(short, first))
    assert not any(e.startswith("R1 분량") for e in blog.check_draft(short, again))


def test_blog_opens_with_why_the_series_started(bi):
    # 2026-10-30 사용자 — 머리말 도입부는 연재를 시작한 이유
    # (오픈소스 흐름 · X 의 개념 → GitHub 구현 · 실무 반영)
    _, body, _ = blog.render(bi, _draft(), published=(), images={})
    head = body[:body.index("***")]
    assert "「깃허브 AI 트렌드 주간 동향」의 1번째 글입니다. 이 연재는 오픈소스의 최근 흐름을" in head
    assert "X(옛 트위터)" in head and "MCP" in head
    marks = ("오픈소스의 본고장", "X(옛 트위터)", "업무에 필요한 것", GOOD["intro"][:12])
    at = [head.index(t) for t in marks]
    assert at == sorted(at)                           # 연재 소개 → 기획 의도 → 이번 주 질문


# --- 저장소 빼기 (결정 67) — 안전 거절로 초안을 못 쓸 때 사람이 정한 저장소는 순위 표에만 ---

LEFT = {**GOOD, "overview": {"heading": "로컬 에이전트가 앞선 한 주", "paras": [
    {"text": "이번 주에는 에이전트를 로컬에서 돌리는 도구가 앞섰습니다.", "sources": ["R1"]},
    {"text": "검색 도구도 함께 올라왔습니다.", "sources": ["R2"]}]},
    "repos": [_repo("R1", "o/a"), _repo("R2", "o/c")]}


@pytest.fixture
def left(tmp_path: Path) -> blog.BlogInput:
    site, priv = _src(tmp_path)
    (priv / "briefings" / f"{W}.md").write_bytes(
        f"---\nweek: {W}\n---\n# 이번 주 AI 트렌드\n\n로컬 에이전트가 앞섰다.\n"
        "- [o/b](https://github.com/o/b) — 제한을 푸는 위험한 방법이다.\n- o/c 도 올랐다.\n".encode())
    return blog.load_input(site, priv, W, leave_out=["o/b"])


def test_blog_leave_out_keeps_the_repo_in_the_rank_table_only(left):
    assert [r.full_name for r in left.repos] == ["o/a", "o/c"] and [r.ref for r in left.repos] == ["R1", "R2"]
    assert [(x.rank, x.full_name) for x in left.left_out] == [(2, "o/b")]
    assert [e["full_name"] for e in left.top] == ["o/a", "o/b", "o/c"]      # 순위 표에는 그대로
    msg = blog.user_message(left)
    # LLM 에는 그 카드도, 브리핑에서 그 저장소를 언급한 줄도 보내지 않는다 — 빼라는 지시만
    assert "o/b 는 에이전트 도구다" not in msg and "위험한 방법" not in msg and "o/c 도 올랐다" in msg
    assert "do not mention or describe" in msg and "2위 o/b" in msg
    assert blog.check_draft(_draft(LEFT), left) == []


def test_blog_checker_rejects_drafts_that_mention_a_left_out_repo(left):
    bad = copy.deepcopy(LEFT)
    bad["overview"]["paras"][1]["text"] = "o/b 도 함께 올라왔습니다."
    errors = blog.check_draft(_draft(bad), left)
    assert any("overview para 2" in e and "o/b" in e for e in errors)
    assert blog.mentions("이번 주 gpu-unlock 은 빨랐습니다.", "z/gpu-unlock")
    assert blog.mentions("Z/GPU-Unlock 을 봅니다.", "z/gpu-unlock")
    assert not blog.mentions("bob 은 아닙니다.", "o/b") and not blog.mentions("gpu-unlocked", "z/gpu-unlock")


def test_blog_render_puts_one_line_where_the_left_out_repo_was(left):
    _, body, res = blog.render(left, _draft(LEFT), published=(), images={})
    assert "### TOP 3 — 지금 뜨는 AI 저장소" in body and "TOP 3 저장소(무엇인가" in body
    assert "2위 o/b — 지난 주 +69,359 스타 · 누적 300,002 · RAG·검색" in body
    o_b = _between(body, "### 2위 o/b", "### 3위 o/c")
    assert o_b == f"### 2위 o/b\n\n{blog.LEFT_OUT_LINE}\n\n"            # 설명·그림 자리 없이 한 줄
    order = ["### 1위 o/a", "### 2위 o/b", "### 3위 o/c", "### 이번 주 숫자를 읽을 때 주의할 점"]
    at = [body.index(h) for h in order]
    assert at == sorted(at) and res.excluded == ()
    doc = blog.images_doc(left, _draft(LEFT), images={}, files={})
    assert f"| 2위 o/b | {blog.LEFT_OUT_IMAGE} |" in doc and "### 2. o/b" not in doc


def test_blog_extra_slots_count_the_left_out_repo(tmp_path):
    site, priv = _src(tmp_path)
    last = blog.load_input(site, priv, W, leave_out=["o/c"])          # 마지막 순위를 빼도 TOP 3 → 4~7
    assert blog.extra_slots(last) == (4, 5, 6, 7)


def test_blog_leave_out_must_name_a_top_repo(tmp_path):
    site, priv = _src(tmp_path)
    with pytest.raises(ValueError, match="o/zzz"):
        blog.load_input(site, priv, W, leave_out=["o/zzz"])


def test_blog_leave_out_is_saved_for_the_rerender(left, tmp_path):
    w = tmp_path / "w"
    stats = blog.run_blog(blog.BlogWriter(MockLLM([_resp(LEFT)])), left, work_dir=w, today=date(2026, 11, 2),
                          published=(), images={}, files={}, log=lambda m: None)
    assert stats["written"] is True and stats["prompts"] == 7             # 0 · 1 · 3 · 4~7 — 2 는 없다
    assert blog.saved_left_out(w, W) == ("o/b",)
    assert blog.saved_left_out(tmp_path / "none", W) == ()
    est = blog.dry_run(blog.BlogWriter(MockLLM([])), left)
    assert est["top"] == ["o/a", "o/c"] and est["left_out"] == ["o/b"]


# --- 결정 72: 2026-11-14 주부터 토 ~ 금 ---


def test_blog_episode_counts_weeks_across_the_cutover():
    # 11-14 주의 앞 주는 11-08(6일 차이) — 날짜 산술(//7)이면 11-14 도 4회가 되어 회차가 겹친다
    assert [blog.episode(w) for w in ("2026-11-08", "2026-11-14", "2026-11-21", "2026-11-28")] == [4, 5, 6, 7]


def _new_week_src(tmp: Path) -> tuple[Path, Path]:
    site, priv = _src(tmp)
    data = json.loads((site / "weeks" / f"{W}.json").read_text(encoding="utf-8"))
    for w, end in (("2026-11-08", "2026-11-14"), ("2026-11-14", "2026-11-20")):
        data["week"], data["week_end"] = w, end
        (site / "weeks" / f"{w}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return site, priv


def test_blog_new_week_compares_with_the_last_old_week(tmp_path):
    site, priv = _new_week_src(tmp_path)
    bi2 = blog.load_input(site, priv, "2026-11-14")
    assert bi2.changes is not None and bi2.changes.prev_week == "2026-11-08"
    assert bi2.episode == 5
    assert "week: 2026년 11월 14일(토) ~ 11월 20일(금)" in blog.user_message(bi2)
    _, body, _ = blog.render(bi2, _draft(), published=(), images={})
    assert "⭐ 집계 기간 : 2026년 11월 14일(토) ~ 11월 20일(금), 하루 경계는 UTC 0시(KST 오전 9시)" in body


def test_blog_previous_told_reads_the_last_old_week_for_the_first_new_week(tmp_path):
    out = tmp_path / "w" / "2026-11-08" / "blog"
    out.mkdir(parents=True)
    (out / "meta.json").write_text(json.dumps({"top": ["o/a"]}), encoding="utf-8")
    parts = {k: {"text": f"{k} 지난 글"} for k in ("what", "why_now", "use_cases")}
    (out / "draft.json").write_text(json.dumps({"repos": [{"ref": "R1", **parts}]}), encoding="utf-8")
    assert blog.previous_told(tmp_path / "w", "2026-11-14") == {
        "o/a": ("what 지난 글", "why_now 지난 글", "use_cases 지난 글")}
