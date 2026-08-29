# GitHub package scope

This package contains the completed strict baseline group for Experiment 4:

- SourceRay baseline: `M=10`, `N=25`, termination `1.0`
- 12/12 registered cases completed
- 20 MATLAB/Zemax comparison rows
- 13/20 rows pass the registered thresholds; 7 documented discrepancies remain in the included reports

The unfinished `M=25, N=100` production attempts are intentionally excluded. Proprietary Zemax binaries, ZRD files, machine-local configuration, MATLAB scratch files, and the externally supplied pasted-text attachment are also excluded so this directory can be uploaded to GitHub as a source-and-results package.

The included reports and `PACKAGE_MANIFEST.json` describe the baseline scope and its documented limits. Configure local MATLAB and OpticStudio paths from `configs/local_paths.example.yaml` before reproducing the workflow.
