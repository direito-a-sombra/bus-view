#!/usr/bin/env python3
"""
Utility module for loading and using spline interpolation models.

Loads spline coefficients from JSON and provides prediction functions.
Can be used in Python backend or transpiled to JavaScript for frontend.
"""

import json
import numpy as np
from pathlib import Path
from scipy.interpolate import BSpline


# Fortaleza, Brazil coordinates
LATITUDE_DEG = -3.717
LATITUDE_RAD = np.deg2rad(LATITUDE_DEG)
SOLAR_DECLINATION_RAD = 0.0
SOLAR_NOON_HOUR = 11.5


def hour_to_solar_elevation(hours, solar_noon=SOLAR_NOON_HOUR):
    """
    Convert clock hours to solar elevation angle (radians).

    Args:
        hours: float or array of hours (7-15)
        solar_noon: local time of solar noon (default 11.5)

    Returns:
        Solar elevation in radians
    """
    hour_angle_deg = (hours - solar_noon) * 15
    hour_angle_rad = np.deg2rad(hour_angle_deg)

    sin_elev = (np.sin(LATITUDE_RAD) * np.sin(SOLAR_DECLINATION_RAD) +
                np.cos(LATITUDE_RAD) * np.cos(SOLAR_DECLINATION_RAD) * np.cos(hour_angle_rad))
    sin_elev = np.clip(sin_elev, -1.0, 1.0)

    return np.arcsin(sin_elev)


class SplineInterpolator:
    """
    Loads and evaluates per-location spline models from JSON.
    """

    def __init__(self, model_path: str):
        """
        Args:
            model_path: Path to spline_coeffs_*.json file
        """
        with open(model_path) as f:
            self.data = json.load(f)

        self.variant = self.data['variant']
        self.metadata = self.data['metadata']
        self.models = {loc['location_id']: loc for loc in self.data['locations']}
        self.solar_noon = self.metadata.get('solar_noon_hour', SOLAR_NOON_HOUR)

        # Pre-build BSpline objects for fast evaluation
        self._splines = {}
        for loc_id, loc in self.models.items():
            knots = np.array(loc['knots'])
            coeffs = np.array(loc['coefficients'])
            intercept = loc['intercept']
            degree = loc['degree']
            self._splines[loc_id] = (BSpline(knots, coeffs, degree), intercept)

    def predict(self, location_id: str, hour: float) -> float:
        """
        Predict sun distance for a location at a specific hour.

        Args:
            location_id: Location ID (string)
            hour: Hour in 7-15 range (float, e.g., 7.5, 10.25, 14.75)

        Returns:
            Predicted sun distance in meters
        """
        if location_id not in self._splines:
            raise KeyError(f"Location {location_id} not found in model")

        spline, intercept = self._splines[location_id]
        solar_elev = hour_to_solar_elevation(np.array([hour]), solar_noon=self.solar_noon)[0]
        return float(spline(solar_elev) + intercept)

    def predict_array(self, location_id: str, hours: np.ndarray) -> np.ndarray:
        """
        Predict sun distances for multiple hours.

        Args:
            location_id: Location ID (string)
            hours: Array of hours

        Returns:
            Array of predicted distances
        """
        if location_id not in self._splines:
            raise KeyError(f"Location {location_id} not found in model")

        spline, intercept = self._splines[location_id]
        solar_elev = hour_to_solar_elevation(hours, solar_noon=self.solar_noon)
        return spline(solar_elev) + intercept

    def get_location_info(self, location_id: str) -> dict:
        """Get metadata for a location."""
        return self.models.get(location_id, {})

    def get_all_locations(self) -> list:
        """Get list of all location IDs and names."""
        return [(loc_id, loc['nome']) for loc_id, loc in self.models.items()]

    def get_training_hours(self) -> np.ndarray:
        """Get the hours used for training (7, 9, 11, 13, 15)."""
        return np.array(self.metadata['known_hours'])


# Convenience function for quick loading
def load_model(variant: str = 'predios', models_dir: str = None) -> SplineInterpolator:
    """
    Load a spline model by variant name.

    Args:
        variant: 'predios' or 'predios_arvores'
        models_dir: Directory containing model files (auto-detected if None)

    Returns:
        SplineInterpolator instance
    """
    if models_dir is None:
        models_dir = Path(__file__).parent / 'models'
    else:
        models_dir = Path(models_dir)

    model_path = models_dir / f'spline_coeffs_{variant}.json'
    return SplineInterpolator(str(model_path))


# JavaScript-compatible export
def export_for_javascript(model_path: str, output_path: str = None,
                          hours_step: float = 0.5) -> dict:
    """
    Export model as a lookup table for JavaScript use.

    Args:
        model_path: Path to spline_coeffs_*.json
        output_path: Optional path to save JS/JSON file
        hours_step: Step size for pre-computed hours (default 0.5h)

    Returns:
        Dict with pre-computed values for each location
    """
    interpolator = SplineInterpolator(model_path)

    hours = np.arange(7, 15 + hours_step/2, hours_step)

    js_data = {
        'variant': interpolator.variant,
        'metadata': {
            'latitude_deg': LATITUDE_DEG,
            'solar_noon_hour': interpolator.solar_noon,
            'hours': hours.tolist(),
            'hours_step': hours_step
        },
        'locations': {}
    }

    for loc_id, (spline, intercept) in interpolator._splines.items():
        loc_info = interpolator.models[loc_id]
        solar_elev = hour_to_solar_elevation(hours, solar_noon=interpolator.solar_noon)
        preds = spline(solar_elev) + intercept

        js_data['locations'][loc_id] = {
            'nome': loc_info['nome'],
            'distances': preds.tolist()
        }

    if output_path:
        with open(output_path, 'w') as f:
            json.dump(js_data, f, separators=(',', ':'))
        print(f"Exported JavaScript lookup table to {output_path}")

    return js_data


if __name__ == '__main__':
    # Demo usage
    print("Loading predios model...")
    model = load_model('predios')

    print(f"Variant: {model.variant}")
    print(f"Locations: {len(model.models)}")
    print(f"Solar noon: {model.solar_noon}")

    # Test predictions for first location
    loc_id = '0'
    loc_info = model.get_location_info(loc_id)
    print(f"\nLocation: {loc_info['nome']} (id={loc_id})")

    for h in [7, 8.5, 10, 11.5, 12.5, 14, 15]:
        pred = model.predict(loc_id, h)
        print(f"  {h}h: {pred:.1f} m")