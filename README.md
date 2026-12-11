# Zemax–MATLAB RCWA Independent Cross-Validation

Independent numerical cross-validation of a TE-polarized reflective aluminum blazed grating (single-zone and incoherent area-weighted dual-zone configurations), comparing an in-house MATLAB Rigorous Coupled-Wave Analysis (RCWA) solver against the Ansys Zemax OpticStudio RCWA diffractive DLL (`srg_user_defined_RCWA.dll`).

## Scientific Scope

This repository provides a **solver-to-solver numerical cross-validation** rather than physical optical measurements. For dual-zone gratings, the two zones are solved independently and combined via incoherent area weighting under the local-periodicity approximation; agreement between solvers verifies consistency of the optical simulation and energy-summation workflow rather than full-wave electromagnetic coupling across zone boundaries.

## Physical Model and Methodology

1. **Grating Geometry & Staircase Discretization**
   - Grating period along $x$, grooves along $y$, plane of incidence $xz$:
     $$p = \frac{1000}{\text{line\_density\_per\_mm}}\;(\mu\text{m}), \qquad H = p \sin\theta_B \cos\theta_B$$
   - Divided into $N$ uniform layers of thickness $\Delta z = H/N$. For layer $l \in \{1,\dots,N\}$ with center height $h_l = H - (l - 0.5)\Delta z$, the metallic region bounds are:
     $$x_L = h_l \cot\theta_B, \qquad x_R = p - h_l \tan\theta_B$$
   - Normalized Zemax user-defined section parameters:
     $$\text{shift} = \frac{x_L + x_R}{2p}, \qquad \text{width} = \frac{x_R - x_L}{p}$$

2. **Materials & Boundary Conditions**
   - Incident medium is air ($n_{\text{inc}} = 1.0$).
   - Aluminum complex refractive index $n - i k$ is linearly interpolated from the shared Rakić–Brendel–Bormann dispersion table (`materials/Al_Rakic_BB_400_1700nm.csv`, 400–1700 nm).
   - The MATLAB reference models a semi-infinite Al substrate; the Zemax `srg_user_defined_RCWA.dll` stack appends a uniform solid Al termination layer (1.0 µm in the baseline runs, with thickness sweeps from 0.2 to 2.0 µm) backed by air.

3. **Polarization & Diffraction Order Mapping**
   - TE polarization ($\mathbf{E} \parallel \hat{y}$); in Zemax, `SourceRay` is configured with `RandomPolarization = false`, `Jx = 0`, `Jy = 1`, `XPhase = YPhase = 0`, `UsePolarization = true`, `SplitNSCRays = true`, `Interpolation = 0`, and `Stochastic mode = 0`.
   - MATLAB harmonic $h = +1$ corresponds to optical diffraction order $m = -1$. In Zemax, propagating orders are mapped strictly from the traced child-ray direction cosines via the grating equation:
     $$l_m = \sin\theta_{\text{inc}} + m\frac{\lambda}{p}$$

4. **Dual-Zone Synthesis & Spectral Grid**
   - Dual-zone target efficiency, total reflectance, transmittance, and absorptance are synthesized from independent single-zone solutions as $\eta_{\text{total}} = w_1 \eta_{\text{zone1}} + (1 - w_1)\eta_{\text{zone2}}$.
   - Spectra span 400–1700 nm at 10 nm steps with 1 nm local refinement around target-order efficiency peaks.

5. **Validation Hierarchy & Metrics**
   - Flat aluminum control (`flat_al_control`) verified against the analytical TE Fresnel reflectance.
   - Cross-solver error metrics reported in fractional efficiency (0–1): MAE, RMSE, 95th-percentile absolute error (`abs_error_p95`), maximum absolute error (`max_abs_error`), maximum absolute error away from Rayleigh anomalies, and peak wavelength shift.
   - Pre-registered comparison thresholds (`configs/experiment_config.yaml`): RMSE $\le 0.005$, P95 $\le 0.01$, max error away from Rayleigh anomalies $\le 0.02$, and passivity excess $R + T - 1 \le 10^{-6}$.

## Repository Structure

```text
.
├── configs/
│   ├── experiment_config.yaml       # Global physics, solver, convergence, and threshold config
│   ├── local_paths.example.yaml     # Template for local MATLAB/OpticStudio paths
│   └── validation_cases.csv         # 12 registered validation cases (1 flat control, 7 single-zone, 4 dual-zone)
├── materials/
│   └── Al_Rakic_BB_400_1700nm.csv   # Shared Al optical constants (400–1700 nm, n and k)
├── matlab/
│   ├── RCWA_Engine_Config.m         # Target-order TE RCWA solver
│   ├── RCWA_Engine_AllOrders.m      # Full-order companion TE RCWA solver
│   └── run_matlab_json.m            # Batch MATLAB entry point driven by Python
├── src/
│   ├── grating_profile.py           # Geometry discretization, material interpolation, order mapping
│   ├── run_matlab_reference.py      # Batch runner for the MATLAB RCWA solver
│   ├── zemax_runner.py              # Python driver for Zemax OpticStudio ZOS-API runs
│   ├── zemax_runner.ps1             # Windows PowerShell 5.1 ZOS-API ray-tracing & ZRD reader
│   ├── run_zemax_chunked.py         # Restartable wavelength-chunked Zemax runner
│   ├── run_convergence_sweeps.py    # Fourier order, layer count, and termination thickness sweeps
│   ├── compare_solvers.py           # Solver alignment, error metrics, convergence summary, and plots
│   └── run_experiment.py            # End-to-end experiment orchestrator
├── scripts/
│   └── check_environment.ps1        # Zemax ZOS-API & RCWA DLL availability check
├── tests/
│   ├── test_grating_profile.py      # Unit tests for geometry, order mapping, and flat profile
│   └── test_schema.py               # Schema tests for case table and raw output CSVs
├── results/
│   ├── raw/matlab/                  # Raw MATLAB RCWA spectra (20 CSV files)
│   ├── raw/zemax/                   # Raw Zemax RCWA spectra (20 CSV files)
│   └── processed/                   # Aligned comparison table, case metrics, and convergence summaries
└── figures/
    ├── comparison_target_efficiency.{png,svg}
    └── comparison_absolute_error.{png,svg}
```

## Summary of Included Results

- **Baseline Full-Spectrum Cross-Validation (`M = 10`, `N = 25`, Al termination `1.0 µm`)**:
  - Completed across all 12 registered cases (20 zone/weighted rows, 3,106 aligned wavelength points) in `results/processed/solver_comparison.csv` and `results/processed/case_metrics.csv`.
  - **Flat Al control**: exact match against TE Fresnel (`MAE = 0.0`, `RMSE = 0.0`).
  - **13 / 20 rows** satisfy all pre-registered cross-solver thresholds, including `flat_al_control`, `single_center` (`RMSE = 0.00110`), `single_low_density` (`RMSE = 6.07e-9`), `single_normal_incidence` (`RMSE = 0.00105`), `single_oblique_incidence` (`RMSE = 0.00108`), `single_steep_blaze` (`RMSE = 0.000169`), `dual_center/weighted` (`RMSE = 0.00376`), and `dual_extreme_angles` (`weighted` `RMSE = 0.000408`).
  - **7 / 20 rows** exceed one or more pre-registered thresholds at the `M = 10, N = 25` baseline: `single_high_density` (`RMSE = 0.00827`), `single_shallow_blaze` (`RMSE = 0.00502`), `dual_center/zone1` (`RMSE = 0.00737`), `dual_weight_high/zone2` (`RMSE = 0.01701`) and `weighted` (`RMSE = 0.00530`), and `dual_weight_low/zone1` (`RMSE = 0.02406`) and `weighted` (`RMSE = 0.00722`).
- **Convergence Sweeps** (`results/processed/convergence_points.csv`, `results/processed/convergence_summary.csv`):
  - For `single_center` (`zone1`, 672 nm), incremental variations between the highest tested settings fall below `1e-3` for Fourier order (`M = 20` vs `25`: `5.79e-4` MATLAB, `5.99e-4` Zemax), layer count (`N = 80` vs `100`: `1.87e-4` MATLAB, `1.98e-4` Zemax), and Al termination thickness (`0.2` to `2.0 µm`: `0.0` change).
  - Single-wavelength `M = 25, N = 100, termination = 1.0 µm` point checks are included for the boundary cases exhibiting larger `M = 10, N = 25` discrepancies.

## Reproducibility

### Prerequisites

- Python 3.10+ with `numpy`, `pandas`, `scipy`, `pyyaml`, `matplotlib`, and `pytest`
- MATLAB (for running `RCWA_Engine_Config.m` / `RCWA_Engine_AllOrders.m`)
- Ansys Zemax OpticStudio (ZOS-API + `srg_user_defined_RCWA.dll`, Windows PowerShell 5.1) to re-run Zemax traces

### Setup and Verification

1. Copy `configs/local_paths.example.yaml` to `configs/local_paths.yaml` and set your local OpticStudio, Zemax user-data, and MATLAB paths.
2. Run unit and schema tests:
   ```powershell
   python -m pytest -q
   ```
3. (Optional, Windows with OpticStudio) Verify ZOS-API and RCWA DLL availability:
   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\check_environment.ps1
   ```

### Running the Pipeline

- Recompute comparison metrics and figures from existing raw outputs:
  ```powershell
  python src/compare_solvers.py --json
  ```
- Re-run the full `M = 10, N = 25` baseline pipeline (MATLAB + chunked Zemax + convergence sweeps + comparison):
  ```powershell
  python src/run_experiment.py --feasible
  ```
- Or run individual components:
  ```powershell
  python src/run_matlab_reference.py --order 10 --layers 25 --tag production
  python src/run_zemax_chunked.py --order 10 --layers 25 --termination 1.0 --chunk-size 5
  python src/run_convergence_sweeps.py
  python src/compare_solvers.py --json
  ```
