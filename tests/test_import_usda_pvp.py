import unittest
from copy import deepcopy
from datetime import date
from unittest.mock import patch

from scripts import import_usda_pvp as pvp


class UsdaRefreshTests(unittest.TestCase):
    since = date(2006, 12, 8)

    def setUp(self):
        self.old = {"source": pvp.SOURCE, "applicationNumber": "202500188",
                    "status": "Application Pending", "date": "2024-12-13"}
        self.usc = {"source": "USPTO Official Gazette", "date": "2026-12-08"}
        self.payload = {"metadata": {"usdaPvp": {"coverageStart": self.since.isoformat()}},
                        "records": [self.usc, self.old]}

    def test_download_failure_keeps_existing_rows(self):
        before = deepcopy(self.payload["records"])
        with patch.object(pvp, "download_report", side_effect=TimeoutError("USDA unavailable")):
            self.assertFalse(pvp.refresh_from_usda(self.payload, self.since))
        self.assertEqual(self.payload["records"], before)
        self.assertEqual(self.payload["metadata"]["usdaPvp"]["checkStatus"], "failed")

    def test_incomplete_report_is_rejected(self):
        replacement = [dict(self.old, applicationNumber="202600999")]
        with patch.object(pvp, "download_report", return_value=b"workbook"), patch.object(pvp, "read_report", return_value=replacement):
            self.assertFalse(pvp.refresh_from_usda(self.payload, self.since))
        self.assertEqual(self.payload["records"], [self.usc, self.old])

    def test_status_change_imports_once(self):
        updated = dict(self.old, status="Certificate Issued", grantDate="2026-01-16")
        with patch.object(pvp, "download_report", return_value=b"workbook"), patch.object(pvp, "read_report", return_value=[updated]) as reader:
            self.assertTrue(pvp.refresh_from_usda(self.payload, self.since))
            imported = self.payload["metadata"]["usdaPvp"]["lastImportedAt"]
            self.assertTrue(pvp.refresh_from_usda(self.payload, self.since))
            reader.assert_called_once()
        self.assertEqual(self.payload["records"], [self.usc, updated])
        self.assertEqual(self.payload["metadata"]["usdaPvp"]["lastImportedAt"], imported)


if __name__ == "__main__":
    unittest.main()
