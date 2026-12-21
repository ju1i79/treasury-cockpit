"""EUR yield curve: ECB market data, Nelson-Siegel-Svensson fit and Euribor forwards.

Data source
-----------
The ECB publishes a daily euro area government yield curve (dataset ``YC``),
estimated with the Nelson-Siegel-Svensson (NSS) model. Spot rates are continuously
compounded, in percent, for maturities from 3 months to 30 years. Two curves are
relevant here:

* ``G_N_A``: AAA-rated euro area central government bonds (default, closest to a
  risk-free curve);
* ``G_N_C``: all euro area central government bonds.

The package ships a snapshot in ``data/ecb_yield_curve.csv`` so that tests and the
dashboard work offline. ``scripts/update_yield_curve.py`` refreshes it.

Model
-----
NSS zero rate for maturity ``t`` in years::

    y(t) = b0
         + b1 * (1 - exp(-t/tau1)) / (t/tau1)
         + b2 * ((1 - exp(-t/tau1)) / (t/tau1) - exp(-t/tau1))
         + b3 * ((1 - exp(-t/tau2)) / (t/tau2) - exp(-t/tau2))

``b0`` is the long-term level, ``b1`` the slope, ``b2`` and ``b3`` two humps.
For fixed ``tau1, tau2`` the model is linear in the betas, so the fit runs an OLS
over a grid of taus and then refines all six parameters with non-linear least squares.

Euribor projection
------------------
A government curve sits below Euribor (credit and liquidity premium of bank
funding). Projected fixings are therefore::

    Euribor_fwd(T) = F_gov(T, T + tenor) + basis

where ``F_gov`` is the simple ACT/360 forward rate from the fitted curve and the
``basis`` is calibrated once so that today's forward equals today's Euribor fixing.
Rate scenarios shift the curve in parallel; the basis stays constant.
"""

from __future__ import annotations

import csv
import io
import math
import re
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

from treasury_cockpit.business_calendar import add_business_days, add_months
from treasury_cockpit.schedule import FIXING_LAG_BUSINESS_DAYS, RateProvider

ECB_API = "https://data-api.ecb.europa.eu/service/data"
ECB_CURVES = {"G_N_A": "AAA-rated euro area government bonds", "G_N_C": "All euro area bonds"}
NSS_PARAMETERS = ("BETA0", "BETA1", "BETA2", "BETA3", "TAU1", "TAU2")
EURIBOR_TENOR_MONTHS = {"EURIBOR_1M": 1, "EURIBOR_3M": 3, "EURIBOR_6M": 6, "EURIBOR_12M": 12}

# Standard tenors downloaded from the ECB (the full set has ~360 series and is slow).
ECB_SPOT_TENORS = ("3M", "6M", "9M", *(f"{y}Y" for y in (*range(1, 11), 12, 15, 20, 25, 30)))
EURIBOR_ECB_SERIES = {
    "EURIBOR_3M": "EURIBOR3MD_",
    "EURIBOR_6M": "EURIBOR6MD_",
    "EURIBOR_12M": "EURIBOR1YD_",
}

_SPOT_SERIES = re.compile(r"^SR_(?:(\d+)Y)?(?:(\d+)M)?$")


def _year_fraction_365(start: date, end: date) -> float:
    return (end - start).days / 365.0


@dataclass(frozen=True, slots=True)
class NelsonSiegelSvensson:
    """NSS parameters. Betas are decimals (``0.025`` = 2.5 %), taus in years."""

    beta0: float
    beta1: float
    beta2: float
    beta3: float
    tau1: float
    tau2: float

    def __post_init__(self) -> None:
        if self.tau1 <= 0 or self.tau2 <= 0:
            raise ValueError("tau1 and tau2 must be positive")

    def zero_rate(self, t: float | np.ndarray) -> np.ndarray | float:
        """Continuously compounded zero rate for maturity ``t`` (years)."""
        t_arr = np.maximum(np.asarray(t, dtype=float), 1e-8)
        x1, x2 = t_arr / self.tau1, t_arr / self.tau2
        f1 = (1 - np.exp(-x1)) / x1
        f2 = f1 - np.exp(-x1)
        f3 = (1 - np.exp(-x2)) / x2 - np.exp(-x2)
        rate = self.beta0 + self.beta1 * f1 + self.beta2 * f2 + self.beta3 * f3
        return float(rate) if np.ndim(t) == 0 else rate

    @classmethod
    def from_ecb(cls, params: Mapping[str, float]) -> NelsonSiegelSvensson:
        """Build from ECB parameters (betas in percent, taus in years)."""
        return cls(
            beta0=params["BETA0"] / 100,
            beta1=params["BETA1"] / 100,
            beta2=params["BETA2"] / 100,
            beta3=params["BETA3"] / 100,
            tau1=params["TAU1"],
            tau2=params["TAU2"],
        )


def _loadings(t: np.ndarray, tau1: float, tau2: float) -> np.ndarray:
    x1, x2 = t / tau1, t / tau2
    f1 = (1 - np.exp(-x1)) / x1
    return np.column_stack(
        [np.ones_like(t), f1, f1 - np.exp(-x1), (1 - np.exp(-x2)) / x2 - np.exp(-x2)]
    )


def fit_nss(maturities: Sequence[float], rates: Sequence[float]) -> NelsonSiegelSvensson:
    """Fit NSS parameters to zero rates (decimals) by least squares.

    Step 1 grid-searches ``tau1 < tau2`` and solves the betas by OLS (the model is
    linear in the betas for fixed taus). Step 2 refines all six parameters with
    bounded non-linear least squares, starting from the best grid point.
    """
    t = np.asarray(maturities, dtype=float)
    y = np.asarray(rates, dtype=float)
    if t.shape != y.shape or t.size < 6:
        raise ValueError("need at least 6 maturity/rate pairs of equal length")
    if np.any(t <= 0):
        raise ValueError("maturities must be positive")

    grid = np.geomspace(0.25, 30, 25)
    best: tuple[float, np.ndarray] | None = None
    for tau1 in grid:
        for tau2 in grid[grid > tau1 * 1.5]:
            x = _loadings(t, tau1, tau2)
            betas, *_ = np.linalg.lstsq(x, y, rcond=None)
            sse = float(np.sum((x @ betas - y) ** 2))
            if best is None or sse < best[0]:
                best = (sse, np.array([*betas, tau1, tau2]))
    assert best is not None

    def residuals(p: np.ndarray) -> np.ndarray:
        return _loadings(t, p[4], p[5]) @ p[:4] - y

    start = best[1]
    lower = [-0.2, -0.3, -0.5, -0.5, 0.05, 0.05]
    upper = [0.3, 0.3, 0.5, 0.5, 30.0, 50.0]
    result = least_squares(residuals, np.clip(start, lower, upper), bounds=(lower, upper))
    p = result.x if result.cost * 2 <= best[0] else start
    return NelsonSiegelSvensson(*map(float, p))


@dataclass(frozen=True, slots=True)
class YieldCurve:
    """A fitted zero curve anchored at ``curve_date``.

    Args:
        curve_date: Market data date; times are ACT/365F years from this date.
        model: Fitted NSS parameters.
        shift_bps: Parallel shift added to every zero rate (scenario analysis).
        name: Label for charts and reports.
    """

    curve_date: date
    model: NelsonSiegelSvensson
    shift_bps: float = 0.0
    name: str = "EUR government (ECB, AAA)"

    def zero_rate(self, day: date) -> float:
        t = max(_year_fraction_365(self.curve_date, day), 0.0)
        return float(self.model.zero_rate(t)) + self.shift_bps / 10_000

    def discount_factor(self, day: date) -> float:
        t = max(_year_fraction_365(self.curve_date, day), 0.0)
        return math.exp(-self.zero_rate(day) * t) if t > 0 else 1.0

    def forward_rate(self, start: date, end: date) -> float:
        """Simple ACT/360 forward rate between ``start`` and ``end`` (money market)."""
        if end <= start:
            raise ValueError("end must be after start")
        tau = (end - start).days / 360
        return (self.discount_factor(start) / self.discount_factor(end) - 1) / tau

    def shifted(self, bps: float) -> YieldCurve:
        """Copy of the curve with an additional parallel shift."""
        return replace(self, shift_bps=self.shift_bps + bps)


@dataclass(frozen=True, slots=True)
class CurveData:
    """ECB market data for one date: spot rates and the ECB's own NSS parameters."""

    curve_date: date
    curve_id: str
    maturities: np.ndarray  # years
    spot_rates: np.ndarray  # decimals, continuously compounded
    ecb_parameters: dict[str, float]  # as published: betas in percent, taus in years

    def fit(self) -> YieldCurve:
        """Fit our own NSS curve to the spot rates."""
        name = f"EUR government ({'AAA' if self.curve_id == 'G_N_A' else 'all'}, ECB)"
        return YieldCurve(self.curve_date, fit_nss(self.maturities, self.spot_rates), name=name)

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame({"maturity_years": self.maturities, "spot_rate": self.spot_rates})


def _parse_spot_series(series: str) -> float | None:
    match = _SPOT_SERIES.match(series)
    if not match or not any(match.groups()):
        return None
    years, months = (int(g) if g else 0 for g in match.groups())
    return years + months / 12


def _curve_data_from_rows(rows: Sequence[Mapping[str, str]], curve_id: str) -> CurveData:
    dates = {r["curve_date"] for r in rows}
    if len(dates) != 1:
        raise ValueError(f"expected one curve date, got {sorted(dates)}")
    spots: dict[float, float] = {}
    params: dict[str, float] = {}
    for r in rows:
        series, value = r["series"], float(r["value"])
        if series in NSS_PARAMETERS:
            params[series] = value
        elif (t := _parse_spot_series(series)) is not None:
            spots[t] = value / 100
    if len(spots) < 6:
        raise ValueError("not enough spot rates in curve data")
    maturities = np.array(sorted(spots))
    return CurveData(
        curve_date=date.fromisoformat(dates.pop()),
        curve_id=curve_id,
        maturities=maturities,
        spot_rates=np.array([spots[t] for t in maturities]),
        ecb_parameters=params,
    )


def load_curve_csv(path: str | Path) -> CurveData:
    """Load a snapshot written by :func:`save_curve_csv`."""
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise ValueError(f"{path}: empty curve file")
    return _curve_data_from_rows(rows, rows[0]["curve_id"])


def save_curve_csv(rows: Sequence[Mapping[str, str]], path: str | Path) -> None:
    """Write raw ECB rows (curve_date, curve_id, series, value) to ``path``."""
    with Path(path).open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["curve_date", "curve_id", "series", "value"])
        writer.writeheader()
        writer.writerows(rows)


def _ecb_csv(url: str, timeout: float) -> list[dict[str, str]]:
    request = urllib.request.Request(url, headers={"Accept": "text/csv"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return list(csv.DictReader(io.StringIO(response.read().decode("utf-8"))))


def fetch_ecb_rows(
    curve_id: str = "G_N_A", on: date | None = None, timeout: float = 180
) -> list[dict[str, str]]:
    """Download spot rates and NSS parameters from the ECB data portal.

    Args:
        curve_id: ``G_N_A`` (AAA) or ``G_N_C`` (all ratings).
        on: Market data date; ``None`` = latest available.
        timeout: HTTP timeout in seconds.

    Returns:
        Rows with ``curve_date``, ``curve_id``, ``series`` and ``value`` (as published).
    """
    if curve_id not in ECB_CURVES:
        raise ValueError(f"unknown ECB curve {curve_id!r}")
    query = f"startPeriod={on}&endPeriod={on}" if on else "lastNObservations=1"
    keys = "+".join([*(f"SR_{t}" for t in ECB_SPOT_TENORS), *NSS_PARAMETERS])
    url = f"{ECB_API}/YC/B.U2.EUR.4F.{curve_id}.SV_C_YM.{keys}?{query}&format=csvdata"
    rows = []
    for record in _ecb_csv(url, timeout):
        series = record["DATA_TYPE_FM"]
        if series in NSS_PARAMETERS or _parse_spot_series(series) is not None:
            rows.append(
                {
                    "curve_date": record["TIME_PERIOD"],
                    "curve_id": curve_id,
                    "series": series,
                    "value": record["OBS_VALUE"],
                }
            )
    if not rows:
        raise ValueError(f"no curve data returned for {curve_id} on {on or 'latest'}")
    # With lastNObservations each series may end on a different day: keep the latest one.
    latest = max(r["curve_date"] for r in rows)
    return sorted(
        (r for r in rows if r["curve_date"] == latest),
        key=lambda r: (r["series"] not in NSS_PARAMETERS, _parse_spot_series(r["series"]) or 0),
    )


def fetch_euribor_monthly(months: int = 1, timeout: float = 180) -> list[dict[str, str]]:
    """Monthly average Euribor rates (percent) from the ECB financial markets dataset ``FM``.

    Daily Euribor fixings are licensed by EMMI; the ECB publishes monthly averages for
    free. They are used as the "current fixing" to calibrate the basis.
    """
    keys = "+".join(EURIBOR_ECB_SERIES.values())
    url = f"{ECB_API}/FM/M.U2.EUR.RT.MM.{keys}.HSTA?lastNObservations={months}&format=csvdata"
    names = {v: k for k, v in EURIBOR_ECB_SERIES.items()}
    return [
        {
            "month": r["TIME_PERIOD"],
            "index": names[r["KEY"].split(".")[6]],
            "rate_pct": r["OBS_VALUE"],
        }
        for r in _ecb_csv(url, timeout)
    ]


def load_euribor_csv(path: str | Path) -> tuple[str, dict[str, float]]:
    """Latest month and Euribor rates (decimals) from a file written by the update script."""
    frame = pd.read_csv(path, dtype={"month": str})
    latest = frame["month"].max()
    rows = frame[frame["month"] == latest]
    return latest, dict(zip(rows["index"], rows["rate_pct"] / 100, strict=True))


def calibrate_basis(curve: YieldCurve, fixings: Mapping[str, float]) -> dict[str, float]:
    """Euribor-minus-government basis per index, so that today's forward equals the fixing.

    Args:
        curve: Unshifted base curve.
        fixings: Current Euribor fixings as decimals, e.g. ``{"EURIBOR_6M": 0.0215}``.
    """
    basis = {}
    spot = add_business_days(curve.curve_date, FIXING_LAG_BUSINESS_DAYS)
    for index, fixing in fixings.items():
        tenor = EURIBOR_TENOR_MONTHS[index]
        basis[index] = fixing - curve.forward_rate(spot, add_months(spot, tenor))
    return basis


def euribor_forward_provider(
    curve: YieldCurve, fixings: Mapping[str, float], shift_bps: float = 0.0
) -> RateProvider:
    """Rate provider that projects Euribor fixings from curve forwards.

    * Fixings on or before the curve date are already known: the current fixing is
      used (historic fixings are not stored; this affects past periods only).
    * Later fixings: forward rate of the (shifted) curve over the Euribor tenor,
      starting at the value date, plus the calibrated basis.

    Args:
        curve: Base curve; the basis is calibrated on it.
        fixings: Current Euribor fixings per index (decimals).
        shift_bps: Parallel scenario shift for fixings after the curve date.
    """
    basis = calibrate_basis(curve, fixings)
    scenario = curve.shifted(shift_bps)

    def provider(index: str, fixing_date: date) -> float:
        if index not in fixings:
            raise KeyError(f"no current fixing for index {index!r}")
        if fixing_date <= curve.curve_date:
            return fixings[index]
        start = add_business_days(fixing_date, FIXING_LAG_BUSINESS_DAYS)
        end = add_months(start, EURIBOR_TENOR_MONTHS[index])
        return scenario.forward_rate(start, end) + basis[index]

    return provider
