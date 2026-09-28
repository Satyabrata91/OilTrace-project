"""
drift/weathering.py — Three-Phase Physical Oil Weathering & Mass Balance Model
Part of OilTrace (SIH26143 / NTRO Problem Statement)

Implements publication-grade physical oil fate and transport kinetics:
  1. Mackay Analytical Evaporation Model (SST & u10 boundary layer transfer)
  2. Water-in-Oil Emulsification Kinetics (Mooney viscosity & mousse formation)
  3. Delvigne & Sweeney Natural Wave Dispersion (droplet entrainment)
  4. Real-time mass balance (volume remaining, emulsion density, and viscosity)
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional


# Standard crude oil assay parameters (density kg/m3, initial viscosity cSt @ 20C, evaporation constants)
CRUDE_ASSAY_DATABASE = {
    "arabian_light": {
        "api_gravity": 33.4,
        "density_kg_m3": 858.0,
        "viscosity_cst": 12.5,
        "evap_c1": 1158.0,
        "evap_c2": 0.045,
        "emuls_max": 0.75,
        "emuls_rate": 0.035,
    },
    "arabian_heavy": {
        "api_gravity": 27.9,
        "density_kg_m3": 888.0,
        "viscosity_cst": 45.0,
        "evap_c1": 1280.0,
        "evap_c2": 0.032,
        "emuls_max": 0.80,
        "emuls_rate": 0.045,
    },
    "bombay_high_crude": {
        "api_gravity": 38.5,
        "density_kg_m3": 832.0,
        "viscosity_cst": 7.8,
        "evap_c1": 1050.0,
        "evap_c2": 0.058,
        "emuls_max": 0.68,
        "emuls_rate": 0.028,
    },
    "bunker_c_fuel": {
        "api_gravity": 12.0,
        "density_kg_m3": 985.0,
        "viscosity_cst": 650.0,
        "evap_c1": 1650.0,
        "evap_c2": 0.010,
        "emuls_max": 0.85,
        "emuls_rate": 0.055,
    },
    "marine_diesel": {
        "api_gravity": 36.0,
        "density_kg_m3": 845.0,
        "viscosity_cst": 4.5,
        "evap_c1": 920.0,
        "evap_c2": 0.085,
        "emuls_max": 0.20,
        "emuls_rate": 0.005,
    },
}


def simulate_oil_weathering(
    hours_elapsed: float,
    wind_speed_ms: float = 6.0,
    water_temp_c: float = 28.0,
    initial_volume_m3: float = 100.0,
    crude_type: str = "bombay_high_crude",
) -> Dict[str, Any]:
    """
    Computes three-phase weathering state for an oil slick after `hours_elapsed`.

    Returns a dict containing:
      - evaporated_fraction: float [0..1]
      - emulsified_water_fraction: float [0..1]
      - dispersed_fraction: float [0..1]
      - volume_surface_remaining_m3: float
      - total_emulsion_volume_m3: float
      - current_viscosity_cst: float
      - current_density_kg_m3: float
      - dispersibility_status: str ("high", "moderate", "refractory")
    """
    t_hours = max(0.01, float(hours_elapsed))
    t_sec = t_hours * 3600.0
    u10 = max(0.5, float(wind_speed_ms))
    temp_k = water_temp_c + 273.15

    assay = CRUDE_ASSAY_DATABASE.get(crude_type.lower(), CRUDE_ASSAY_DATABASE["bombay_high_crude"])

    # 1. Mackay Evaporation Kinetics
    # Mass transfer coefficient Km = 0.0025 * U10^0.78 (m/s)
    km = 0.0025 * (u10 ** 0.78)
    theta = (km * t_sec) / 5.0  # calibrated characteristic evaporation exposure (Stiver & Mackay 1984)
    c1 = assay["evap_c1"]
    c2 = assay["evap_c2"]

    # Fraction evaporated F_e
    log_arg = 1.0 + (c2 * theta * (temp_k / c1))
    f_evap = (temp_k / c1) * math.log(max(1.0, log_arg))
    f_evap = min(0.65, max(0.0, f_evap))

    # 2. Water-in-Oil Emulsification Kinetics (Mousse Formation)
    # Rate proportional to square of wind speed (wave dissipation energy)
    emuls_max = assay["emuls_max"]
    k_em = assay["emuls_rate"]
    y_water = emuls_max * (1.0 - math.exp(-k_em * ((u10 + 1.0) ** 1.8) * t_hours / 24.0))
    y_water = min(emuls_max, max(0.0, y_water))

    # 3. Delvigne & Sweeney Natural Wave Dispersion (entrainment into water column)
    # Entrainment rate per unit area increases sharply above breaking wave threshold (u10 > 5 m/s)
    if u10 > 5.0:
        disp_rate_per_hour = 0.0018 * ((u10 - 4.5) ** 1.5) / 24.0
        f_disp = 1.0 - math.exp(-disp_rate_per_hour * t_hours)
    else:
        f_disp = 0.0005 * t_hours
    f_disp = min(0.40, max(0.0, f_disp))

    # 4. Mass Balance and Physical State Evolution
    f_remaining = max(0.05, 1.0 - f_evap - f_disp)
    vol_oil_rem = initial_volume_m3 * f_remaining

    # Emulsion volume expands due to incorporated water
    vol_emulsion = vol_oil_rem / max(0.05, 1.0 - y_water)

    # Mooney Equation for Emulsion Viscosity:
    # mu_em = mu_0 * exp(2.5 * Y / (1 - 0.65 * Y)) * exp(c_evap * F_e)
    mu_0 = assay["viscosity_cst"]
    mooney_factor = math.exp(min(12.0, (2.5 * y_water) / max(0.05, 1.0 - 0.65 * y_water)))
    evap_visc_factor = math.exp(min(6.0, 4.0 * f_evap))
    current_viscosity = mu_0 * mooney_factor * evap_visc_factor

    # Density evolution
    rho_water = 1025.0  # sea water kg/m3
    rho_oil_aged = assay["density_kg_m3"] * (1.0 + 0.12 * f_evap)
    current_density = y_water * rho_water + (1.0 - y_water) * rho_oil_aged

    # Dispersibility assessment (chemical dispersants ineffective above 10,000 cSt)
    if current_viscosity < 2000.0:
        dispersibility = "high"
    elif current_viscosity < 10000.0:
        dispersibility = "moderate"
    else:
        dispersibility = "refractory"

    # 5. 3D Hinze Wave Entrainment & Stokes Buoyant Rise Dynamics across 5 Droplet Bins
    droplet_dynamics = compute_3d_droplet_dynamics(
        oil_density_kg_m3=current_density,
        wind_speed_ms=u10,
        dispersed_fraction=f_disp,
    )

    return {
        "crude_type": crude_type,
        "hours_elapsed": round(t_hours, 2),
        "evaporated_fraction": round(f_evap, 4),
        "evaporated_percentage": round(f_evap * 100.0, 1),
        "emulsified_water_fraction": round(y_water, 4),
        "emulsified_water_percentage": round(y_water * 100.0, 1),
        "dispersed_fraction": round(f_disp, 4),
        "submerged_fraction": round(droplet_dynamics["submerged_fraction"], 4),
        "volume_surface_remaining_m3": round(vol_oil_rem, 2),
        "total_emulsion_volume_m3": round(vol_emulsion, 2),
        "current_viscosity_cst": round(current_viscosity, 1),
        "current_density_kg_m3": round(current_density, 1),
        "dispersibility_status": dispersibility,
        "droplet_bins": droplet_dynamics["bins"],
        "mixed_layer_depth_m": round(droplet_dynamics["mixed_layer_depth_m"], 2),
        "water_column_profile": droplet_dynamics["water_column_profile"],
    }


def compute_3d_droplet_dynamics(
    oil_density_kg_m3: float,
    wind_speed_ms: float = 6.0,
    dispersed_fraction: float = 0.05,
) -> Dict[str, Any]:
    """
    Computes 3D oil droplet entrainment and vertical distribution based on:
    - Delvigne & Sweeney (1988) power-law size distribution N(d) ~ d^(-2.3) -> V(d) ~ d^(0.7)
    - Stokes' Law terminal buoyant rise velocity: w_r = g * d^2 * (rho_w - rho_o) / (18 * mu_w)
    - Wave-driven turbulent vertical mixing velocity w_* = 0.0012 * U_10
    - Mixed layer depth z_mix ~ 1.5 * H_s
    """
    g = 9.81
    rho_water = 1025.0
    mu_water = 0.0010  # Pa.s (approx 1 cP for seawater @ 28C)
    u10 = max(0.5, float(wind_speed_ms))
    delta_rho = max(0.0, rho_water - oil_density_kg_m3)

    # 5 standard oceanographic droplet size bins (microns)
    bin_diameters_um = [25.0, 50.0, 120.0, 300.0, 800.0]
    bin_labels = [
        "Micro-droplet (permanently entrained)",
        "Fine droplet (slow rise)",
        "Medium droplet (equilibrium)",
        "Coarse droplet (buoyant)",
        "Surfacing globule (rapid rise)",
    ]

    # Delvigne & Sweeney volume weighting: V(d) ~ d^0.70
    vol_weights_raw = [d ** 0.70 for d in bin_diameters_um]
    sum_w = sum(vol_weights_raw)
    mass_fractions = [w / sum_w for w in vol_weights_raw]

    # Turbulent mixing vertical velocity scale w_* (m/s)
    w_star = 0.0012 * u10

    bins_info = []
    total_submerged_ratio = 0.0

    for d_um, label, frac in zip(bin_diameters_um, bin_labels, mass_fractions):
        d_m = d_um * 1e-6
        # Stokes terminal buoyant rise velocity (m/s)
        if delta_rho > 0:
            w_r = (g * (d_m ** 2) * delta_rho) / (18.0 * mu_water)
        else:
            w_r = 0.0  # Neutrally buoyant or sank

        # Submerged fraction in mixed layer: turbulent suspension vs rise
        # f_sub = w_* / (w_* + w_r)
        f_sub = w_star / (w_star + w_r) if (w_star + w_r) > 0 else 0.5
        total_submerged_ratio += frac * f_sub

        bins_info.append({
            "diameter_um": d_um,
            "label": label,
            "mass_fraction": round(frac, 4),
            "rise_velocity_ms": round(w_r, 6),
            "rise_velocity_mh": round(w_r * 3600.0, 2),
            "submerged_fraction": round(f_sub, 4),
        })

    # Total dispersed oil that remains submerged below the surface skin
    submerged_frac_slick = dispersed_fraction * total_submerged_ratio

    # Mixed layer depth (m)
    h_s = 0.0246 * (u10 ** 2)  # Empirical wind-sea significant wave height
    z_mix = max(2.0, min(35.0, 1.5 * h_s))

    # Water column vertical concentration profile C(z) = C_0 * exp(-z / (0.4 * z_mix))
    depth_samples = [0.0, 1.0, 2.5, 5.0, 7.5, 10.0, 15.0]
    profile = []
    for z in depth_samples:
        rel_c = math.exp(-z / max(1.0, 0.45 * z_mix))
        profile.append({
            "depth_m": z,
            "relative_concentration": round(rel_c, 3),
            "submerged_concentration_ppm": round(rel_c * submerged_frac_slick * 45.0, 2),
        })

    return {
        "bins": bins_info,
        "submerged_fraction": submerged_frac_slick,
        "mixed_layer_depth_m": z_mix,
        "water_column_profile": profile,
    }


class WeatheringState:
    """Object representation of the three-phase oil weathering state."""

    def __init__(
        self,
        oil_type: str,
        age_hours: float,
        evaporated_fraction: float,
        emulsification_water_content: float,
        dispersed_fraction: float,
        viscosity_cst: float,
        density_kg_m3: float,
        volume_remaining_m3: float,
        total_emulsion_volume_m3: float,
        dispersibility: str,
        slick_area_km2: float = 5.0,
        slick_thickness_um: float = 25.0,
        submerged_fraction: float = 0.0,
        droplet_bins: Optional[List[Dict[str, Any]]] = None,
        water_column_profile: Optional[List[Dict[str, Any]]] = None,
    ):
        self.oil_type = oil_type
        self.age_hours = age_hours
        self.evaporated_fraction = evaporated_fraction
        self.emulsification_water_content = emulsification_water_content
        self.dispersed_fraction = dispersed_fraction
        self.viscosity_cst = viscosity_cst
        self.density_kg_m3 = density_kg_m3
        self.volume_remaining_m3 = volume_remaining_m3
        self.total_emulsion_volume_m3 = total_emulsion_volume_m3
        self.dispersibility = dispersibility
        self.slick_area_km2 = slick_area_km2
        self.slick_thickness_um = slick_thickness_um
        self.submerged_fraction = submerged_fraction
        self.droplet_bins = droplet_bins or []
        self.water_column_profile = water_column_profile or []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "oil_type": self.oil_type,
            "age_hours": round(self.age_hours, 2),
            "evaporated_fraction": round(self.evaporated_fraction, 4),
            "emulsification_water_content": round(self.emulsification_water_content, 4),
            "dispersed_fraction": round(self.dispersed_fraction, 4),
            "submerged_fraction": round(self.submerged_fraction, 4),
            "viscosity_cst": round(self.viscosity_cst, 1),
            "density_kg_m3": round(self.density_kg_m3, 1),
            "volume_remaining_m3": round(self.volume_remaining_m3, 2),
            "total_emulsion_volume_m3": round(self.total_emulsion_volume_m3, 2),
            "dispersibility": self.dispersibility,
            "slick_area_km2": round(self.slick_area_km2, 2),
            "slick_thickness_um": round(self.slick_thickness_um, 1),
            "droplet_bins": self.droplet_bins,
            "water_column_profile": self.water_column_profile,
        }


def simulate_weathering(
    oil_type: str = "bombay_high_crude",
    age_hours: float = 24.0,
    wind_speed_ms: float = 6.0,
    sst_c: float = 28.0,
    initial_volume_m3: float = 100.0,
    slick_area_km2: float = 5.0,
) -> WeatheringState:
    """
    Simulates Mackay three-phase weathering kinetics and returns a WeatheringState object.
    """
    raw = simulate_oil_weathering(
        hours_elapsed=age_hours,
        wind_speed_ms=wind_speed_ms,
        water_temp_c=sst_c,
        initial_volume_m3=initial_volume_m3,
        crude_type=oil_type if oil_type in CRUDE_ASSAY_DATABASE else "bombay_high_crude",
    )

    # Thickness evolution based on remaining volume & spreading area
    # Volume remaining (m3) / Area (m2) * 1e6 um/m
    area_m2 = max(100.0, slick_area_km2 * 1e6)
    thickness_um = max(0.1, (raw["total_emulsion_volume_m3"] / area_m2) * 1e6)

    return WeatheringState(
        oil_type=oil_type,
        age_hours=float(age_hours),
        evaporated_fraction=raw["evaporated_fraction"],
        emulsification_water_content=raw["emulsified_water_fraction"],
        dispersed_fraction=raw["dispersed_fraction"],
        viscosity_cst=raw["current_viscosity_cst"],
        density_kg_m3=raw["current_density_kg_m3"],
        volume_remaining_m3=raw["volume_surface_remaining_m3"],
        total_emulsion_volume_m3=raw["total_emulsion_volume_m3"],
        dispersibility=raw["dispersibility_status"],
        slick_area_km2=float(slick_area_km2),
        slick_thickness_um=thickness_um,
        submerged_fraction=raw.get("submerged_fraction", 0.0),
        droplet_bins=raw.get("droplet_bins", []),
        water_column_profile=raw.get("water_column_profile", []),
    )


def generate_weathering_time_series(
    oil_type: str = "bombay_high_crude",
    total_hours: float = 48.0,
    dt_hours: float = 1.0,
    wind_speed_ms: float = 6.0,
    sst_c: float = 28.0,
    initial_volume_m3: float = 100.0,
    initial_area_km2: float = 5.0,
) -> Dict[str, Any]:
    """
    Generates a full hourly time-series (0 to total_hours) of physical weathering states,
    ideal for frontend stacked area chart visualization, droplet size profiles, and
    mass balance auditing.
    """
    safe_hours = max(1.0, min(168.0, float(total_hours)))
    safe_dt = max(0.25, min(6.0, float(dt_hours)))
    steps = int(math.ceil(safe_hours / safe_dt)) + 1

    series = []
    for s in range(steps):
        t_h = round(s * safe_dt, 2)
        if t_h > safe_hours:
            t_h = safe_hours

        # Spreading area evolution (Fay regime: expansion ~ t^0.375)
        if t_h <= 0.01:
            cur_area = max(0.1, initial_area_km2 * 0.25)
        else:
            cur_area = initial_area_km2 * (0.25 + 0.75 * math.pow(min(1.0, t_h / 24.0), 0.375))

        state = simulate_weathering(
            oil_type=oil_type,
            age_hours=max(0.01, t_h),
            wind_speed_ms=wind_speed_ms,
            sst_c=sst_c,
            initial_volume_m3=initial_volume_m3,
            slick_area_km2=cur_area,
        )

        d = state.to_dict()
        d["time_hours"] = t_h
        d["surface_oil_remaining_fraction"] = round(max(0.0, 1.0 - d["evaporated_fraction"] - d["dispersed_fraction"]), 4)
        series.append(d)

    latest = series[-1]
    return {
        "oil_type": oil_type,
        "total_hours": safe_hours,
        "wind_speed_ms": wind_speed_ms,
        "sst_c": sst_c,
        "initial_volume_m3": initial_volume_m3,
        "time_series": series,
        "droplet_distribution": latest.get("droplet_bins", []),
        "water_column_profile": latest.get("water_column_profile", []),
    }
