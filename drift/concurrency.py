"""
drift/concurrency.py — Centralized Thread-Safe NetCDF Access & Concurrency Control
Part of OilTrace (SIH26143 / NTRO Problem Statement)

Guarantees thread-safe access to underlying C-libraries (NetCDF4 / HDF5)
across all asynchronous FastAPI endpoints and background worker threads.
"""

from __future__ import annotations

import functools
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("drift.concurrency")

# Unified global re-entrant lock for all NetCDF file operations
GLOBAL_NETCDF_LOCK = threading.RLock()

# In-memory dataset cache: path -> (mtime, dataset)
_DATASET_CACHE: Dict[str, Any] = {}
_MAX_CACHED_DATASETS = 16


def get_cached_dataset(filepath: Optional[str], engine: str = "netcdf4"):
    """
    Thread-safely opens or retrieves an xarray.Dataset from in-memory cache.
    Re-uses file handles to prevent [WinError 32] lock collisions on Windows.
    """
    if not filepath:
        return None

    import xarray as xr

    resolved = str(Path(filepath).resolve())
    if not os.path.exists(resolved):
        raise FileNotFoundError(f"Forcing NetCDF file not found: {resolved}")

    mtime = os.path.getmtime(resolved)

    with GLOBAL_NETCDF_LOCK:
        if resolved in _DATASET_CACHE:
            cached_mtime, ds = _DATASET_CACHE[resolved]
            if cached_mtime == mtime:
                return ds
            else:
                try:
                    ds.close()
                except Exception:
                    pass
                _DATASET_CACHE.pop(resolved, None)

        if len(_DATASET_CACHE) >= _MAX_CACHED_DATASETS:
            oldest_key = next(iter(_DATASET_CACHE))
            try:
                _DATASET_CACHE[oldest_key][1].close()
            except Exception:
                pass
            _DATASET_CACHE.pop(oldest_key, None)

        try:
            ds = xr.open_dataset(resolved, engine=engine)
        except Exception:
            ds = xr.open_dataset(resolved)

        _DATASET_CACHE[resolved] = (mtime, ds)
        return ds


def evict_cached_dataset(filepath: Optional[str]):
    """Safely closes and evicts a specific dataset from the in-memory cache upon read error."""
    if not filepath:
        return
    resolved = str(Path(filepath).resolve())
    with GLOBAL_NETCDF_LOCK:
        if resolved in _DATASET_CACHE:
            try:
                _DATASET_CACHE[resolved][1].close()
            except Exception:
                pass
            _DATASET_CACHE.pop(resolved, None)


def close_cached_datasets():
    """Closes all cached dataset handles upon application shutdown or cache purge."""
    with GLOBAL_NETCDF_LOCK:
        for path, (_, ds) in list(_DATASET_CACHE.items()):
            try:
                ds.close()
            except Exception:
                pass
        _DATASET_CACHE.clear()
