"""Map a directory of invoice contracts to CSV and a review report."""

import argparse
import csv
import json
import sys
from pathlib import Path
from uuid import UUID

from mapper import HEADER, MappingError, map_one, validate_contract


def process(directory):
    rows = []
    report = {"ok_count": 0, "review": [], "duplicate_uuids": []}
    seen = set()
    for path in sorted(directory.glob("*.json")):
        folio = None
        try:
            with path.open(encoding="utf-8") as file:
                document = json.load(file)
            validate_contract(document)
            invoice = document["invoice"]
            folio = invoice["folio"]
            raw_uuid = invoice["cfdi"]["uuid"]
            if raw_uuid:
                uuid = str(UUID(raw_uuid))
                if uuid in seen:
                    report["duplicate_uuids"].append(uuid)
                    raise MappingError(f"Duplicate UUID in batch: {raw_uuid}")
                # REVIEW: The first schema-valid occurrence reserves its UUID even if mapping fails.
                seen.add(uuid)
            mapped, _ = map_one(document, num=f"{report['ok_count'] + 1:04d}")
            rows.extend(mapped)
            report["ok_count"] += 1
        except (OSError, UnicodeError, json.JSONDecodeError, MappingError) as exc:
            report["review"].append({"folio": folio, "error": f"{path.name}: {exc}"})
    return rows, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Directory containing invoice JSON files")
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        print(f"Error: not a directory: {args.directory}", file=sys.stderr)
        return 1
    csv_path = Path("polizas.csv")
    report_path = Path("report.json")
    if csv_path.exists() or report_path.exists():
        print("Error: polizas.csv or report.json already exists in the working directory", file=sys.stderr)
        return 1
    try:
        rows, report = process(args.directory)
        with csv_path.open("x", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(HEADER)
            writer.writerows(rows)
        with report_path.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
    except (OSError, UnicodeError, csv.Error) as exc:
        print(f"Error writing batch output: {exc}", file=sys.stderr)
        return 1
    print(f"Mapped {report['ok_count']}; review {len(report['review'])}", file=sys.stderr)
    return 1 if report["review"] else 0


if __name__ == "__main__":
    sys.exit(main())
