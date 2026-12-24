import json
from unittest.mock import MagicMock, patch

import pytest

import main
import report
from nodes import reader
from nodes.fetcher import _fetch_feed

LONG = "Oil fell 3% to $90 on Tuesday. " * 40


def article(title="Oil falls", value=-1, channel="supply", **extra):
    return {"title": title, "summary": "short", "source": "Rigzone", "url": "https://x.com/a",
            "published": "2026-12-24T10:00:00+00:00", "sentiment": "medium bearish", "sentiment_value": value,
            "sentiment_score": float(value), "channel": channel, "impact_level": "medium",
            "impact_reason": "why", **extra}


class TestReader:
    def test_lead_ends_at_a_sentence(self):
        assert reader.lead("One two three. Four five six. Seven eight", 32) == "One two three. Four five six."
        assert reader.lead("short") == "short"
        assert reader.lead("word " * 50, 22) == "word word word word…"

    def test_tidy_drops_repeated_title_and_site_header(self):
        page = "This is an entry from: Live\nOil falls\n24 December 2026 20:36 GMT\nThe news.\nOil falls again."
        assert reader.tidy("Oil Falls", page) == "The news.\nOil falls again."

    @patch("nodes.reader.requests.get")
    def test_google_news_links_are_not_fetched(self, get):
        assert reader.page_text("https://news.google.com/rss/articles/abc") == ""
        assert reader.page_text("file:///etc/passwd") == ""
        get.assert_not_called()

    @patch("nodes.reader.requests.get")
    def test_robots_txt_is_respected(self, get):
        reader._robots.cache_clear()
        get.return_value = MagicMock(ok=True, text="User-agent: *\nDisallow: /")
        assert reader.page_text("https://no-robots.example/a") == ""
        assert get.call_count == 1  # solo robots.txt
        reader._robots.cache_clear()

    @pytest.mark.parametrize("summary, expected", [
        ("Oil fell 3% to $90.", "Oil fell 3% to $90."),
        ("Oil fell 7% to $90.", ""),  # el 7 no esta en el articulo
    ])
    def test_summary_with_invented_figures_is_rejected(self, summary, expected):
        with patch("nodes.reader.requests.post") as post:
            post.return_value.json.return_value = {"message": {"content": json.dumps({"summary": summary})}}
            assert reader.summarize_page("Oil", LONG) == expected

    def test_model_failure_falls_back_to_the_original_text(self):
        with patch("nodes.reader.page_text", return_value=LONG), \
             patch("nodes.reader.requests.post", side_effect=OSError):
            result = reader.read_node({"scored_articles": [article()]})["scored_articles"][0]
        assert result["reading"].startswith("Oil fell 3%") and result["reading"].endswith(".")

    def test_only_news_that_counts_uses_the_model(self):
        articles = [article(), article(channel="none"), article(source="GNews OPEC", url="")]
        with patch("nodes.reader.page_text", side_effect=lambda url: LONG if url else ""), \
             patch("nodes.reader.summarize_page", return_value="SUMMARY") as summarize:
            texts = [a["reading"] for a in reader.read_node({"scored_articles": articles})["scored_articles"]]
        assert summarize.call_count == 1
        assert texts[0] == "SUMMARY" and texts[1].startswith("Oil fell") and texts[2] == ""


    @patch("nodes.reader.requests.get")
    def test_utf8_page_without_declared_charset(self, get):
        page = "<html><body><article>" + "<p>This week’s oil rally lost momentum on Thursday.</p>" * 9 + "</article></body></html>"
        get.return_value = MagicMock(ok=True, text="", content=page.encode())
        reader._robots.cache_clear()
        assert "week’s" in reader.page_text("https://utf8.example/a")
        reader._robots.cache_clear()


class TestReport:
    def test_order(self):
        articles = [article("none", 0, "none"), article("weak", -1, reading="t"),
                    article("headline only", -2, source="GNews OPEC"), article("strong", -2, reading="t")]
        assert [a["title"] for a in report.ordered(articles)] == ["strong", "weak", "headline only", "none"]

    def test_nothing_is_cut_and_lines_fit(self, capsys):
        title, text = "A long headline about oil " * 8 + "END", "A sentence to read. " * 30 + "FINISH"
        report.print_articles([article(title, reading=text)], "2026-12-24T12:00:00+00:00")
        out = capsys.readouterr().out
        assert "END" in out and "FINISH" in out and "2h ago" in out
        assert max(map(len, out.splitlines())) <= report.MAX_WIDTH

    def test_unclear_direction_is_shown_as_such(self, capsys):
        report.print_articles([article("Hormuz reopens", 0, "unclear")], "")
        out = capsys.readouterr().out
        assert "DIRECTION UNCLEAR, NOT COUNTED" in out and "BEARISH" not in out

    def test_control_characters_do_not_reach_the_terminal(self, capsys):
        report.print_articles([article("Oil \x1b[2J\x07falls", reading="a\x1b]0;x\x07b")], "")
        out = capsys.readouterr().out
        assert "\x1b" not in out and "\x07" not in out

    def test_open_uses_the_number_shown(self, tmp_path):
        output = tmp_path / "output.json"
        output.write_text(json.dumps({"scored_articles": [
            article("b", -1, url="https://x.com/b", reading="t"), article("a", -2, url="https://x.com/a", reading="t"),
            article("c", 0, "none", url="javascript:alert(1)")]}))
        with patch("main.OUTPUT", output), patch("main.webbrowser.open") as browser:
            main.open_article(1)
            browser.assert_called_once_with("https://x.com/a")
            for bad in (0, 3, 4):  # fuera de rango, enlace que no es web, fuera de rango
                with pytest.raises(SystemExit):
                    main.open_article(bad)
        assert browser.call_count == 1


@patch("nodes.fetcher.requests.get")
class TestFeedOptions:
    def _feed(self, get, titles, **options):
        items = "".join(f"<item><title>{t}</title><link>https://x.com/{i}</link></item>" for i, t in enumerate(titles))
        get.return_value.content = f"<rss version='2.0'><channel>{items}</channel></rss>".encode()
        return [a["title"] for a in _fetch_feed({"name": "T", "url": "https://x.com", **options})]

    def test_own_limit(self, get):
        titles = [f"Oil {i}" for i in range(9)]
        assert len(self._feed(get, titles)) == 5
        assert len(self._feed(get, titles, limit=7)) == 7

    def test_only_oil(self, get):
        assert self._feed(get, ["Brent slips", "Fed holds rates"], only_oil=True) == ["Brent slips"]

    def test_no_prices_leaves_room_for_facts(self, get):
        titles = ["Oil falls 3%", "Brent near $90", "Tanker hit off Oman"]
        assert self._feed(get, titles, no_prices=True, limit=1) == ["Tanker hit off Oman"]

    def test_outlets_that_republish_old_news_are_blocked(self, get):
        assert self._feed(get, ["Oil up - EnergyNow.com", "Oil up - Reuters"]) == ["Oil up - Reuters"]
