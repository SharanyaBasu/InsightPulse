"""Export the reviewed Step 13 walk-forward tables without opening final-test data."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "markdown_files/scenario_modeling/13_ALL_TARGETS_REPORT.md"
OUTPUT = ROOT / "frontend/src/context/validation-v1.json"


def export_report():
    """Join metrics, volatility breakdowns and worst residuals by target."""
    text = REPORT.read_text(encoding="utf-8")

    def table(header, count=12):
        lines = text[text.index("| " + header + " |"):].splitlines()
        records = [list(map(str.strip, line.strip("|").split("|")))
                   for line in lines[2:2 + count] if line.startswith("|")]
        if len(records) != count:
            raise ValueError(f"Incomplete table {header}")
        return records

    folds = table("Fold | Training samples", 5)
    volatility = {row[0]: row[3:] for row in table("Target | Fold MAE SD")}
    worst = {row[0]: row[1:] for row in table("Target | Worst sample")}
    targets = []
    for name, _, mae, rmse, r2, direction, benchmark, change, wins, _ in table("Target | Final alpha | MAE"):
        targets.append(dict(name=name, mae=mae, rmse=rmse, r2=r2, direction=direction,
                            benchmark=benchmark, change=change, wins=wins,
                            vix=volatility[name], worst=worst[name],
                            unit="bps" if name=="10-year yield" else "pp"))
    return dict(version="Ridge v1.0.0", start=folds[0][4][:10], end=folds[-1][4][-10:],
                count=sum(int(row[5]) for row in folds), folds=len(folds), targets=targets)


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(export_report(), indent=2) + "\n", encoding="utf-8")
