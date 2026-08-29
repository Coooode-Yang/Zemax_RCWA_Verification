from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
RAW_COLUMNS = {
    "solver", "case_id", "zone", "wavelength_nm", "line_density_per_mm", "period_um",
    "blaze_angle_deg", "incidence_angle_deg", "polarization", "fourier_max_order",
    "layer_count", "termination_um", "diffraction_order", "efficiency", "r_total",
    "t_total", "absorptance", "passivity_excess", "direction_l", "direction_m",
    "direction_n", "status", "message",
}


def test_raw_schema_if_outputs_exist():
    paths = list((ROOT / "results/raw/matlab").glob("*.csv")) + list((ROOT / "results/raw/zemax").glob("*.csv"))
    for path in paths:
        frame = pd.read_csv(path, nrows=1)
        assert RAW_COLUMNS.issubset(frame.columns), path


def test_case_table_is_unique_and_complete():
    cases = pd.read_csv(ROOT / "configs/validation_cases.csv")
    assert cases.case_id.is_unique
    assert len(cases) == 12
    assert cases.enabled.astype(str).str.lower().isin(["true", "1", "yes"]).sum() == 12
