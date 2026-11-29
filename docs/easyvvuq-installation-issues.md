# EasyVVUQ: Installation and Runtime Issues on Minimal Servers (No C Compiler)

## Summary

While deploying EasyVVUQ (dev branch) on a production server (Ubuntu 24.04, Python 3.12,
no C compiler, no sudo access), we encountered several issues that prevent the
library from being installed or imported on minimal environments. This document
records all issues found and the solutions applied, so the EasyVVUQ team can review
and incorporate them upstream.

## Environment

- **OS:** Ubuntu 24.04 LTS (x86_64)
- **Python:** 3.12.3
- **EasyVVUQ branch:** dev (cloned 2026-11-29)
- **EasyVVUQ version:** 1.3.0.1
- **C compiler:** None (no gcc, cc, clang, make)
- **sudo access:** No
- **numpy:** 2.5.5 (system-installed via pip)
- **scipy:** 1.18.1

## Issue 1: `actions/__init__.py` unconditionally imports optional backends

### Description

`src/easyvvuq/actions/__init__.py` unconditionally imports three optional backend
modules:

```python
from .execute_qcgpj import QCGPJPool, EasyVVUQBasicTemplate, EasyVVUQParallelTemplate
from .execute_kubernetes import ExecuteKubernetes
from .execute_slurm import ExecuteSLURM
```

On a minimal server without QCG, Kubernetes, or Slurm installed, these imports
raise `ModuleNotFoundError`, which prevents the entire `easyvvuq` package from
being imported.

### Root cause

The imports are not guarded. Any environment missing these optional packages
cannot use EasyVVUQ at all, even for basic local execution (`ExecuteLocal`).

### Solution

Guard each import with `try/except ImportError` and set the names to `None`:

```python
try:
    from .execute_qcgpj import QCGPJPool, EasyVVUQBasicTemplate, EasyVVUQParallelTemplate
except ImportError:
    QCGPJPool = None
    EasyVVUQBasicTemplate = None
    EasyVVUQParallelTemplate = None
try:
    from .execute_kubernetes import ExecuteKubernetes
except ImportError:
    ExecuteKubernetes = None
try:
    from .execute_slurm import ExecuteSLURM
except ImportError:
    ExecuteSLURM = None
```

This follows the same pattern already used elsewhere in EasyVVUQ for optional
dependencies.

### Patch file

`patches/easyvvuq-optional-backends.patch` (in the homepot-client repo)

---

## Issue 2: `action_statuses.py` — `isinstance(self.pool, None)` crash

### Description

When `QCGPJPool` is `None` (because the QCG import failed in Issue 1), the
`collate()` method in `src/easyvvuq/actions/action_statuses.py` calls:

```python
if isinstance(self.pool, QCGPJPool):
```

This raises `TypeError: isinstance() arg 2 must be a type, a tuple of types,
or a union` because `None` is not a valid type for `isinstance`.

### Root cause

The `isinstance` check does not account for `QCGPJPool` being `None`.

### Solution

Guard the check with a `None` test:

```python
if QCGPJPool is not None and isinstance(self.pool, QCGPJPool):
    as_completed_fn = self.pool.as_completed
    self.add_collate_callback(self.pool.convert_results)
```

### Patch file

`patches/easyvvuq-action-statuses-guard.patch` (in the homepot-client repo)

---

## Issue 3: `pycairo` in `requirements.txt` (not a runtime dependency)

### Description

`requirements.txt` (line 162) includes `pycairo==1.29.0`, which requires a C
compiler (gcc) to build from source. There is no pre-built wheel for this
platform/Python combination. `pycairo` is **not** listed in `pyproject.toml`'s
`dependencies`, meaning it is not a runtime dependency of EasyVVUQ — it is a
development/documentation dependency.

The install script (`install_EasyVVUQ.sh`) runs `pip install -r requirements.txt`
as Step 5, which aborts on `pycairo` before reaching Step 6 (`pip install -e .`).
This blocks the entire installation on any server without a C compiler.

### Root cause

`pycairo` is a dev/doc dependency that was included in the runtime requirements
file. The install script does not distinguish between runtime and dev
dependencies.

### Solution

Move `pycairo` (and other dev/doc/test dependencies) to a separate
`requirements-dev.txt` file. The install script's Step 5 should install from
`requirements.txt` (runtime only). Step 6 (`pip install -e .`) installs the
core runtime dependencies from `pyproject.toml`.

Alternatively, split the requirements into:
- `requirements.txt` — runtime dependencies only
- `requirements-dev.txt` — dev, doc, test dependencies (including pycairo)

---

## Issue 4: Missing transitive dependencies

### Description

After skipping Step 5 (due to the pycairo failure), many packages that
EasyVVUQ needs at runtime were not installed. The following were missing and
had to be installed manually:

- `dill` (core)
- `tqdm` (core)
- `cerberus` (core)
- `tomli` (core)
- `squarify` (core)
- `SALib` (sampling)
- `dask` (actions)
- `distributed` (dask distributed)
- `SQLAlchemy` (campaign DB)
- `h5py` (decoders)
- `scikit-learn` (analysis — GaussianProcess)
- `setuptools_scm` (version detection)
- `jinja2` (templates)
- `PyYAML` (config loading — used by downstream consumers)
- `psutil` (telemetry — used by downstream consumers)
- `matplotlib` (plot generation)
- `scipy` (study 3, chaospy)

### Root cause

These are either not listed in `pyproject.toml`'s `dependencies` or are
transitive dependencies that pip should have resolved. When Step 5
(`requirements.txt`) is skipped, Step 6 (`pip install -e .`) should install
them from `pyproject.toml`, but some may be missing from the dependency list.

### Solution

Verify that `pyproject.toml`'s `dependencies` list is complete. The following
packages are used by EasyVVUQ modules but may not be in the core list:

- `cerberus` (used in `params_specification.py`)
- `squarify` (used in plotting)
- `SALib` (used in sensitivity analysis)
- `scikit-learn` (used in `gp_analyse.py`)
- `h5py` (used in `hdf5.py` decoder)
- `jinja2` (used in templates)
- `tqdm` (used in progress bars)
- `setuptools_scm` (used for version detection)
- `tomli` (used for config parsing)
- `dask` (used in actions)
- `distributed` (used by dask)
- `dill` (used in data serialization)
- `SQLAlchemy` (used in campaign DB)

If these are intentional optional dependencies, they should be listed under
`[project.optional-dependencies]` with clear install instructions.

---

## Issue 5: `scipy.special.btdtri` removed in scipy >= 1.14

### Description

`chaospy` 4.3.x calls `scipy.special.btdtri`, which was removed in
scipy >= 1.14. EasyVVUQ users need a workaround:

```python
import scipy.special
if not hasattr(scipy.special, "btdtri"):
    scipy.special.btdtri = scipy.special.betaincinv
```

### Root cause

`chaospy` 4.3.x uses the deprecated `btdtri` function. Newer scipy versions
removed it in favor of `betaincinv`.

### Solution

Either:
1. Update the chaospy dependency to a version that uses `betaincinv` directly.
2. Document the workaround (as we have done in Study 3's runner).

With `chaospy==4.3.21` and `scipy==1.17.1`, the workaround is still needed.

---

## Issue 6: Install script resilience

### Description

The install script (`install_EasyVVUQ.sh`) uses `set -e`, which causes it to
abort on the first failure. When Step 5 (`pip install -r requirements.txt`)
fails on `pycairo`, the entire installation stops — even though Steps 6 and 7
would work without it.

### Solution

Make the install script more resilient:
1. Split `requirements.txt` into runtime and dev dependencies.
2. Use `pip install -r requirements.txt || true` for optional packages.
3. Add a `--skip-pycairo` flag or similar.
4. Or: install runtime deps first (Step 6), then optionally install dev deps
   (Step 5) with a warning on failure.

---

## Environment-specific notes (NOT EasyVVUQ issues)

1. **No C compiler on server:** `pycairo` and `numpoly` need compilation.
   Workaround: use numpoly 1.2.14 (pure-Python wheel) instead of 1.3.9.
2. **No sudo access:** Cannot install system packages (`build-essential`,
   `python3-dev`). Workaround: use pre-built wheels only.
3. **`/opt` not writable:** EasyVVUQ was installed under `/home/demouser/easyvvuq`
   instead of `/opt/easyvvuq`. Override with `EASYVVUQ_DIR`.

## Summary of patches applied (in homepot-client repo)

| Patch file | Target | Change |
|---|---|---|
| `patches/easyvvuq-optional-backends.patch` | `src/easyvvuq/actions/__init__.py` | Guard QCG/Kubernetes/Slurm imports with try/except |
| `patches/easyvvuq-action-statuses-guard.patch` | `src/easyvvuq/actions/action_statuses.py` | Guard `isinstance(self.pool, QCGPJPool)` against None |

These patches are applied during the UQ venv setup (`scripts/setup-uq-venv.sh`)
and are documented here for the EasyVVUQ team to review and incorporate upstream.

## Reproduction steps

1. Provision an Ubuntu 24.04 server without `build-essential` or `python3-dev`.
2. Clone EasyVVUQ dev branch: `git clone -b dev https://github.com/UCL-CCS/EasyVVUQ.git /opt/easyvvuq`
3. Run `cd /opt/easyvvuq && bash install_EasyVVUQ.sh`
4. Observe failure at Step 5: `pycairo==1.29.0` fails to build (no gcc).
5. Even if Step 5 is skipped, Step 6 (`pip install -e .`) fails on `numpoly==1.3.9`.
6. After installing numpoly 1.2.14 manually, Step 6 succeeds, but runtime imports
   fail on missing transitive deps (dill, cerberus, tqdm, etc.).
7. After installing all transitive deps, `import easyvvuq` fails on
   `execute_qcgpj` (no qcg) and `execute_kubernetes`/`execute_slurm`.
8. After patching those imports, `collate()` crashes on `isinstance(self.pool, None)`.

## Recommended fix priority

1. **High:** Issues 1 and 2 (optional backend imports + isinstance guard) —
   these block ALL usage on minimal servers.
2. **Medium:** Issue 3 (pycairo in requirements.txt) — blocks the install script.
3. **Medium:** Issue 4 (missing transitive deps) — causes runtime import errors.
4. **Low:** Issue 5 (btdtri alias) — workaround exists, informational.
5. **Low:** Issue 6 (install script resilience) — nice-to-have.