import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from scripts import refresh_uspto_grants as refresh
from scripts.check_material_refresh import material_records


ISSUE = {"url": "https://patentsgazette.uspto.gov/week49", "date": "2026-12-08"}
ISSUE_PAGE = """
var patentListString = "11900000,PP037862,PP037863";
var strHtmlFolder = "html/1553-2";
var IssueDate = "20261208";
"""


class GazetteRefreshTests(unittest.TestCase):
    def test_index_accepts_homepage_and_trailing_slash(self):
        index = """
        <a href="https://patentsgazette.uspto.gov/week49/index.htm"><span>December 8, 2026</span></a>
        <a href='https://patentsgazette.uspto.gov/week48/'>December 01, 2026</a>
        """
        self.assertEqual(refresh.parse_index(index), [
            ISSUE,
            {"url": "https://patentsgazette.uspto.gov/week48", "date": "2026-12-01"},
        ])

    def test_issue_page_rejects_a_cached_prior_year(self):
        cached = ISSUE_PAGE.replace("20261208", "20251209")
        with self.assertRaisesRegex(ValueError, "20251209"):
            refresh.parse_issue_page(cached, ISSUE)

    def test_issue_falls_back_after_connection_failure(self):
        with patch.object(refresh, "fetch_text", side_effect=[OSError("connection reset"), ISSUE_PAGE]) as fetch:
            rows = refresh.parse_issue(ISSUE)
        self.assertTrue(fetch.call_args_list[0].args[0].endswith("?issue=20261208"))
        self.assertEqual([row["number"] for row in rows], ["PP037862", "PP037863"])

    def test_recent_issue_with_no_plant_grants_is_valid(self):
        issue_page = ISSUE_PAGE.replace(",PP037862,PP037863", "")
        self.assertEqual(refresh.parse_issue_page(issue_page, ISSUE), [])
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        self.assertTrue(refresh.issue_is_stale("2026-11-17", now))
        self.assertFalse(refresh.issue_is_stale("2026-12-01", now))

    def test_link_check_timestamps_do_not_trigger_a_rebuild(self):
        before = {"records": [{"id": "PP37862", "sourceUrl": "old", "verifiedAt": "earlier"}]}
        after = {"records": [{"id": "PP37862", "sourceUrl": "old", "verifiedAt": "later"}]}
        self.assertEqual(material_records(before), material_records(after))
        after["records"][0]["sourceUrl"] = "new"
        self.assertNotEqual(material_records(before), material_records(after))


if __name__ == "__main__":
    unittest.main()
