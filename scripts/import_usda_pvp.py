"""Import the public USDA PVPO Application Status Report."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "plant_patents.json"
REPORT_URL = "https://www.ams.usda.gov/services/plant-variety-protection/application-status"
WORKBOOK_URL = "https://www.ams.usda.gov/sites/default/files/media/USPVPApplicationStatusReport.xlsx"
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
SOURCE = "USDA PVPO Application Status Report"
KIND = "USDA PVPA/PVP"

# Exact USDA common names keep field crops and ornamentals out of the sourcing view.
CROP_NAMES = {name.lower(): name for name in (
    "Almond", "Apple", "Apricot", "Artichoke", "Asparagus", "Avocado", "Basil",
    "Bean", "Beet", "Blackberry", "Blueberry", "Broccoli", "Cabbage", "Carrot",
    "Celery", "Chestnut", "Chicory", "Coriander", "Cucumber", "Endive", "Grapefruit",
    "Kale", "Kiwifruit", "Lemon", "Lettuce", "Lime", "Mandarin", "Melon", "Olive",
    "Onion", "Orange", "Oregano", "Papaya", "Parsley", "Parsnip", "Passion Fruit",
    "Peach", "Pear", "Pepper", "Pistachio", "Plantain", "Pomegranate", "Potato",
    "Pummelo", "Pumpkin", "Radish", "Raspberry", "Rutabaga", "Shallot", "Spinach",
    "Squash", "Strawberry", "Swiss Chard", "Taro", "Tomato", "Turmeric", "Turnip",
    "Walnut", "Watermelon",
)}
CROP_NAMES.update({
    "arugula": "Arugula", "arugula - rocket, wild": "Arugula", "cornsalad": "Cornsalad",
    "prunus rootstock": "Prunus Rootstock", "cherry, sweet": "Cherry-Sweet",
    "cherry, sour": "Cherry-Tart", "chestnut, american": "Chestnut",
    "grapevine": "Grape", "grape, table": "Grape", "corn, sweet": "Sweet Corn",
    "onion, bunching": "Onion", "orange, trifoliate": "Citrus Rootstock",
    "radish, daikon": "Radish", "sweet potato": "Sweetpotato",
    "avocado, rootstock": "Avocado Rootstock", "blueberry, rootstock": "Blueberry Rootstock",
    "bean, common": "Bean", "bean, garden": "Bean", "bean, faba": "Bean",
    "bean, lima": "Bean", "bean, french": "Bean", "pea, garden": "Pea", "pea": "Pea",
})


def pvp_number(value: str) -> str:
    match = re.fullmatch(r"(?:USPVPA?\s+)?(\d{7}|\d{9})(?:_\d+)?", str(value).strip(), re.I)
    return match[1].zfill(9) if match else ""


def date_value(value) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(value.strip(), "%m/%d/%Y").date()


def read_report(path: Path, since: date) -> list[dict]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = iter(workbook.active.values)
        for values in rows:
            headers = [str(value or "").strip() for value in values]
            if "Application #" in headers:
                break
        required = {"Application #", "Common Name", "Application Date", "Issued Date",
                    "Applicant", "Certificate Status", "Status Date", "Variety Name",
                    "Experimental Name", "Scientific Name", "Years Protected"}
        if not required.issubset(headers):
            raise ValueError("Missing USDA columns: " + ", ".join(sorted(required - set(headers))))
        records = {}
        for values in rows:
            row = dict(zip(headers, values))
            crop = CROP_NAMES.get(str(row.get("Common Name") or "").strip().lower())
            if not crop:
                continue
            applied = date_value(row.get("Application Date"))
            issued = date_value(row.get("Issued Date"))
            if not any(day and day >= since for day in (applied, issued)):
                continue
            number = pvp_number(row.get("Application #"))
            if not number:
                raise ValueError(f"Unexpected USDA application number: {row.get('Application #')!r}")
            status = str(row.get("Certificate Status") or "").strip().replace("Abondoned", "Abandoned")
            status_date = date_value(row.get("Status Date"))
            variety = str(row.get("Variety Name") or row.get("Experimental Name") or "").strip()
            record = {
                "id": f"USDA-PVP-{number}", "source": SOURCE, "sourceKind": KIND,
                "primarySource": f"USPVP {number}", "applicationNumber": number,
                "date": (issued or applied).isoformat(), "applicationDate": applied.isoformat() if applied else "",
                "grantDate": issued.isoformat() if issued else "", "crop": crop,
                "cultivar": variety, "breederReference": str(row.get("Experimental Name") or "").strip(),
                "applicant": str(row.get("Applicant") or "").strip(),
                "status": status, "statusDate": status_date.isoformat() if status_date else "",
                "speciesLatinName": str(row.get("Scientific Name") or "").strip(),
                "protectionYears": row.get("Years Protected"), "country": "US",
                "sourceUrl": REPORT_URL,
            }
            if number in records and record != records[number]:
                raise ValueError(f"Conflicting USDA rows for {number}")
            records[number] = record
        if not records:
            raise ValueError("No in-scope USDA records. Dashboard file was not changed.")
        return list(records.values())
    finally:
        workbook.close()


def apply_report(payload: dict, official: list[dict], since: date, *, automatic: bool) -> None:
    numbers = {row["applicationNumber"] for row in official}
    previous = payload["records"]
    prior_official = {row["applicationNumber"]: row for row in previous if row.get("source") == SOURCE}
    missing = prior_official.keys() - numbers
    if automatic and missing:
        raise ValueError(f"USDA report omitted {len(missing):,} existing applications. Review the report before replacing the snapshot.")
    metadata = payload["metadata"].setdefault("usdaPvp", {})
    metadata.update(coverageStart=since.isoformat(), recordCount=len(official), sourceUrl=REPORT_URL)
    if prior_official == {row["applicationNumber"]: row for row in official}:
        print(f"USDA record content unchanged ({len(official):,} records).")
        return
    remaining = [
        row for row in previous if row.get("source") != SOURCE
        and not (row.get("sourceKind") == KIND and pvp_number(row.get("primarySource")) in numbers)
    ]
    records = sorted(remaining + official, key=lambda row: row.get("date") or "", reverse=True)
    payload["records"] = records
    payload["metadata"]["recordCount"] = len(records)
    metadata["lastImportedAt"] = datetime.now(timezone.utc).isoformat()
    print(f"Imported {len(official):,} USDA records, replacing {len(previous) - len(remaining):,} prior rows.")
    print(Counter(row["status"] for row in official))


def save_payload(payload: dict) -> None:
    temp = DATA_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(DATA_PATH)


def download_report() -> bytes:
    request = Request(WORKBOOK_URL, headers={"User-Agent": "VarietyRightsDashboard/1.0"})
    with urlopen(request, timeout=30) as response:
        content = response.read(MAX_DOWNLOAD_BYTES + 1)
    if len(content) > MAX_DOWNLOAD_BYTES or not content.startswith(b"PK\x03\x04"):
        raise ValueError("USDA download was not the expected Excel workbook")
    return content


def refresh_from_usda(payload: dict, since: date) -> bool:
    metadata = payload["metadata"].setdefault("usdaPvp", {})
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        content = download_report()
        digest = sha256(content).hexdigest()
        if digest != metadata.get("workbookSha256") or metadata.get("coverageStart") != since.isoformat():
            with TemporaryDirectory() as directory:
                path = Path(directory) / "usda-pvp.xlsx"
                path.write_bytes(content)
                apply_report(payload, read_report(path, since), since, automatic=True)
            metadata["workbookSha256"] = digest
        else:
            print("USDA workbook unchanged.")
    except (OSError, ValueError, BadZipFile, InvalidFileException) as exc:
        metadata["checkStatus"] = "failed"
        metadata["lastCheckedAt"] = checked_at
        print(f"::warning title=USDA PVP refresh::{exc}")
        return False
    metadata.update(lastCheckedAt=checked_at, lastSuccessfulCheckAt=checked_at, checkStatus="ok")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("workbook", type=Path, nargs="?")
    source.add_argument("--download", action="store_true", help="Fetch the official monthly USDA report.")
    parser.add_argument("--since", type=date.fromisoformat)
    args = parser.parse_args()
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    metadata = payload["metadata"].get("usdaPvp", {})
    since = args.since or date.fromisoformat(metadata.get("coverageStart") or "2006-12-08")
    if args.download:
        success = refresh_from_usda(payload, since)
        save_payload(payload)
        return 0 if success else 1
    apply_report(payload, read_report(args.workbook, since), since, automatic=False)
    # Force the next automated check to verify any manually imported snapshot.
    payload["metadata"]["usdaPvp"].pop("workbookSha256", None)
    save_payload(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
