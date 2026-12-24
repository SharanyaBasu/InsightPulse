"""Optional, offline acceptance check against the original state-only research cache."""
import json
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from scenario_modeling.src.current_market_state import STATE_KEYS
from scenario_modeling.src.state_features import build_state_for_cutoffs


DATA = Path(__file__).resolve().parents[2] / "data/scenario_playground"
REF = DATA / "interim/features/state"
PAIRS = [
    ("2013-08-05", "2013-08-01"),
    ("2020-04-24", "2020-04-22"),
    ("2021-11-08", "2021-11-04"),
    ("2022-06-15", "2022-06-14"),
    ("2023-11-06", "2023-11-02"),
]


def compare_states():
    keys = ["sample_date", "state_cutoff_date"]
    samples = pd.DataFrame(PAIRS, columns=keys)
    rebuilt, provenance, *_ = build_state_for_cutoffs(samples, raw_root=DATA / "raw")
    def aligned(frame):
        indexed = frame.set_index(keys)
        if not indexed.index.is_unique:
            raise ValueError("Nonunique state-only sample/cutoff pair")
        return indexed.loc[PAIRS, :]
    actual = aligned(rebuilt)[list(STATE_KEYS)].to_numpy(float)
    reference = aligned(pd.read_csv(REF / "state_features.csv"))[list(STATE_KEYS)].to_numpy(float)
    saved = aligned(pd.read_csv(REF / "state_feature_availability_audit.csv"))
    audit = aligned(provenance)
    pd.testing.assert_index_equal(audit.columns, saved.columns)
    diff = np.abs(actual - reference)
    relative = np.divide(diff, np.abs(reference), where=reference != 0,
                         out=np.zeros_like(diff))
    return {sample: dict(
        passed=int(np.isclose(actual[i], reference[i], atol=1e-10, rtol=1e-10).sum()),
        max_abs=float(diff[i].max()), max_rel=float(relative[i].max()),
        provenance_fields=len(saved.columns),
        provenance_differences=audit.columns[(audit.iloc[i] != saved.iloc[i]).to_numpy()].tolist(),
    ) for i, (sample, _) in enumerate(PAIRS)}


@unittest.skipUnless((REF / "state_features.csv").is_file(), "local state-only research cache needed")
class HistoricalParity(unittest.TestCase):
    def test_original_five_cutoffs(self):
        self.assertEqual(len(STATE_KEYS), 45)
        self.assertNotIn("oil_volatility_20d_annualized_pct", STATE_KEYS)
        metrics = compare_states()
        print(json.dumps(metrics, indent=2))
        for sample, row in metrics.items():
            with self.subTest(sample=sample):
                self.assertEqual(row["passed"], 45)
                self.assertEqual(row["provenance_differences"], [])
