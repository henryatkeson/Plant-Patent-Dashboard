"""Import the public USDA PVPO Application Status Report."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path
import re

from openpyxl import load_workbook


DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "plant_patents.json"
REPORT_URL = "https://www.ams.usda.gov/services/plant-variety-protection/application-status"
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--since", type=date.fromisoformat, default=date(2006, 12, 8))
    args = parser.parse_args()
    official = read_report(args.workbook, args.since)
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    numbers = {row["applicationNumber"] for row in official}
    previous = payload["records"]
    remaining = [
        row for row in previous if row.get("source") != SOURCE
        and not (row.get("sourceKind") == KIND and pvp_number(row.get("primarySource")) in numbers)
    ]
    records = sorted(remaining + official, key=lambda row: row.get("date") or "", reverse=True)
    payload["records"] = records
    payload["metadata"]["recordCount"] = len(records)
    payload["metadata"]["usdaPvp"] = {
        "coverageStart": args.since.isoformat(),
        "recordCount": len(official),
        "sourceUrl": REPORT_URL,
    }
    temp = DATA_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(DATA_PATH)
    print(f"Imported {len(official):,} USDA records, replacing {len(previous) - len(remaining):,} prior rows.")
    print(Counter(row["status"] for row in official))


if __name__ == "__main__":
    main()
