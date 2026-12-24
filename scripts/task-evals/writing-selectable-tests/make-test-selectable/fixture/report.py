import csv
from pathlib import Path

rows = list(csv.reader((Path(__file__).parent / "data" / "items.csv").open(encoding="utf-8")))
print("total: %d" % len(rows))
