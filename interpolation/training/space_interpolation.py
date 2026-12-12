#!/usr/bin/env python3
"""
Spatial interpolation of spline coefficients.

Enables prediction at any (lat, lon, hour) by:
1. Spatially interpolating the 7 spline parameters (6 coeffs + intercept) at query location
2. Evaluating the reconstructed spline at query hour using solar elevation

Uses RBF (Radial Basis Function) interpolation with thin-plate spline kernel.
"""

import json
import numpy as np
from pathlib import Path
from scipy.interpolate import RBFInterpolator
from scipy.interpolate import BSpline
import joblib


# Fortaleza, Brazil coordinates
LATITUDE_DEG = -3.717
LATITUDE_RAD = np.deg2rad(LATITUDE_DEG)
SOLAR_DECLINATION_RAD = 0.0
SOLAR_NOON_HOUR = 11.5


def hour_to_solar_elevation(hours, solar_noon=SOLAR_NOON_HOUR):
    """Convert clock hours to solar elevation angle (radians)."""
    hour_angle_deg = (hours - solar_noon) * 15
    hour_angle_rad = np.deg2rad(hour_angle_deg)

    sin_elev = (np.sin(LATITUDE_RAD) * np.sin(SOLAR_DECLINATION_RAD) +
                np.cos(LATITUDE_RAD) * np.cos(SOLAR_DECLINATION_RAD) * np.cos(hour_angle_rad))
    sin_elev = np.clip(sin_elev, -1.0, 1.0)

    return np.arcsin(sin_elev)


def polygon_centroid(coords):
    """Compute centroid of polygon (mean of vertices, excluding closing duplicate)."""
    ring = coords[0]
    if np.allclose(ring[0], ring[-1]):
        ring = ring[:-1]
    return np.array(ring).mean(axis=0)


class SpatialSplineInterpolator:
    """
    Spatial interpolation of per-location spline models.

    Loads pre-trained per-location spline coefficients and builds
    RBF interpolators for each of the 7 parameters (6 coeffs + intercept).
    """

    def __init__(self, coeffs_path: str, geojson_path: str = None,
                 kernel: str = 'thin_plate_spline', smoothing: float = 1000):
        """
        Args:
            coeffs_path: Path to spline_coeffs_*.json
            geojson_path: Path to original GeoJSON (for centroids).
                          If None, tries to infer from coeffs_path.
            kernel: RBF kernel ('thin_plate_spline', 'cubic', 'quintic', 'linear')
            smoothing: Smoothing parameter for RBF
        """
        # Load spline coefficients
        with open(coeffs_path) as f:
            self.coeffs_data = json.load(f)

        self.variant = self.coeffs_data['variant']
        self.metadata = self.coeffs_data['metadata']
        self.solar_noon = self.metadata.get('solar_noon_hour', SOLAR_NOON_HOUR)

        # Load or compute centroids
        if geojson_path is None:
            # Try to infer geojson path
            geojson_path = Path(coeffs_path).parent.parent.parent / 'satellites/data/sat_hex_sun.geojson'

        self.centroids = self._compute_centroids(geojson_path)

        # Build parameter arrays
        self._build_parameter_arrays()

        # Create RBF interpolators for each parameter
        self._build_rbf_interpolators(kernel=kernel, smoothing=smoothing)

        print(f"Loaded {self.variant}: {len(self.location_ids)} locations")
        print(f"Centroids range: lon [{self.centroids[:,0].min():.4f}, {self.centroids[:,0].max():.4f}], "
              f"lat [{self.centroids[:,1].min():.4f}, {self.centroids[:,1].max():.4f}]")

    def _compute_centroids(self, geojson_path: str) -> np.ndarray:
        """Compute centroids for all valid locations."""
        with open(geojson_path) as f:
            geojson = json.load(f)

        # Build lookup: location_id -> centroid
        centroid_lookup = {}
        for feat in geojson['features']:
            loc_id = str(feat['properties']['id'])
            centroid_lookup[loc_id] = polygon_centroid(feat['geometry']['coordinates'])

        # Extract centroids in same order as coeffs_data
        centroids = []
        valid_ids = []

        for loc in self.coeffs_data['locations']:
            loc_id = str(loc['location_id'])
            if loc_id in centroid_lookup:
                centroids.append(centroid_lookup[loc_id])
                valid_ids.append(loc_id)
            else:
                print(f"Warning: No centroid for location {loc_id}")

        self.location_ids = valid_ids
        return np.array(centroids)

    def _build_parameter_arrays(self):
        """Build arrays of spline parameters aligned with centroids."""
        n_params = 7  # 6 coefficients + 1 intercept
        n_locs = len(self.location_ids)

        self.params = np.zeros((n_locs, n_params))

        for i, loc_id in enumerate(self.location_ids):
            # Find matching location in coeffs_data
            loc_data = None
            for loc in self.coeffs_data['locations']:
                if str(loc['location_id']) == loc_id:
                    loc_data = loc
                    break

            if loc_data is None:
                raise ValueError(f"Location {loc_id} not found in coeffs data")

            self.params[i, :6] = loc_data['coefficients']
            self.params[i, 6] = loc_data['intercept']

        # Store knots and degree (same for all locations)
        first_loc = self.coeffs_data['locations'][0]
        self.knots = np.array(first_loc['knots'])
        self.degree = first_loc['degree']

    def _build_rbf_interpolators(self, kernel: str = 'thin_plate_spline',
                                  smoothing: float = 1000):
        """Create RBF interpolator for each of the 7 parameters."""
        self.rbf_interpolators = []

        for p in range(self.params.shape[1]):
            rbf = RBFInterpolator(
                self.centroids,
                self.params[:, p],
                kernel=kernel,
                smoothing=smoothing
            )
            self.rbf_interpolators.append(rbf)

        print(f"Built {len(self.rbf_interpolators)} RBF interpolators "
              f"(kernel={kernel}, smoothing={smoothing})")

    def predict(self, lon: float, lat: float, hour: float) -> float:
        """
        Predict sun distance at arbitrary (lon, lat, hour).

        Args:
            lon: Longitude
            lat: Latitude
            hour: Hour (7-15)

        Returns:
            Predicted sun distance in meters
        """
        # Interpolate spline parameters at query location
        query_point = np.array([[lon, lat]])
        params = np.array([rbf(query_point)[0] for rbf in self.rbf_interpolators])

        coeffs = params[:6]
        intercept = params[6]

        # Evaluate spline at solar elevation
        solar_elev = hour_to_solar_elevation(np.array([hour]), solar_noon=self.solar_noon)[0]
        spline = BSpline(self.knots, coeffs, self.degree)

        return float(spline(solar_elev) + intercept)

    def predict_batch(self, lons: np.ndarray, lats: np.ndarray, hours: np.ndarray) -> np.ndarray:
        """
        Batch prediction for multiple points.

        Args:
            lons: Array of longitudes
            lats: Array of latitudes
            hours: Array of hours

        Returns:
            Array of predicted distances
        """
        n = len(lons)
        if len(lats) != n or len(hours) != n:
            raise ValueError("All input arrays must have same length")

        # Interpolate parameters for all query points
        query_points = np.column_stack([lons, lats])
        params = np.zeros((n, 7))

        for p in range(7):
            params[:, p] = self.rbf_interpolators[p](query_points)

        # Evaluate spline for each point
        solar_elevs = hour_to_solar_elevation(hours, solar_noon=self.solar_noon)
        preds = np.zeros(n)

        for i in range(n):
            coeffs = params[i, :6]
            intercept = params[i, 6]
            spline = BSpline(self.knots, coeffs, self.degree)
            preds[i] = spline(solar_elevs[i]) + intercept

        return preds

    def save(self, output_path: str):
        """Save interpolators to joblib file."""
        save_data = {
            'variant': self.variant,
            'centroids': self.centroids,
            'location_ids': self.location_ids,
            'params': self.params,
            'knots': self.knots,
            'degree': self.degree,
            'solar_noon': self.solar_noon,
            'metadata': self.metadata,
            'rbf_kernel': 'thin_plate_spline',  # Would need to store actual kernel
            'rbf_smoothing': 1000,
        }
        joblib.dump(save_data, output_path)
        print(f"Saved spatial interpolator to {output_path}")

    @classmethod
    def load(cls, path: str):
        """Load saved spatial interpolator."""
        data = joblib.load(path)
        obj = cls.__new__(cls)
        obj.variant = data['variant']
        obj.centroids = data['centroids']
        obj.location_ids = data['location_ids']
        obj.params = data['params']
        obj.knots = data['knots']
        obj.degree = data['degree']
        obj.solar_noon = data['solar_noon']
        obj.metadata = data['metadata']

        # Rebuild RBF interpolators
        obj.rbf_interpolators = []
        for p in range(7):
            rbf = RBFInterpolator(
                obj.centroids,
                obj.params[:, p],
                kernel=data.get('rbf_kernel', 'thin_plate_spline'),
                smoothing=data.get('rbf_smoothing', 1000)
            )
            obj.rbf_interpolators.append(rbf)

        print(f"Loaded spatial interpolator for {obj.variant}: {len(obj.location_ids)} locations")
        return obj


def train_spatial_models(coeffs_dir: str = None, geojson_path: str = None,
                         output_dir: str = None,
                         kernel: str = 'thin_plate_spline', smoothing: float = 1000):
    """
    Train spatial interpolators for both variants.

    Args:
        coeffs_dir: Directory with spline_coeffs_*.json files
        geojson_path: Path to original GeoJSON
        output_dir: Directory to save spatial interpolators
        kernel: RBF kernel type
        smoothing: RBF smoothing parameter
    """
    if coeffs_dir is None:
        coeffs_dir = Path(__file__).parent / 'models'
    else:
        coeffs_dir = Path(coeffs_dir)

    if geojson_path is None:
        geojson_path = coeffs_dir.parent.parent / 'satellites/data/sat_hex_sun.geojson'

    if output_dir is None:
        output_dir = coeffs_dir
    else:
        output_dir = Path(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)

    for variant in ['predios', 'predios_arvores']:
        coeffs_path = coeffs_dir / f'spline_coeffs_{variant}.json'
        output_path = output_dir / f'spatial_interpolator_{variant}.joblib'

        print(f"\n{'='*60}")
        print(f"Training spatial interpolator: {variant}")
        print(f"{'='*60}")

        interpolator = SpatialSplineInterpolator(
            str(coeffs_path),
            str(geojson_path),
            kernel=kernel,
            smoothing=smoothing
        )

        interpolator.save(str(output_path))

    print("\n✓ Spatial interpolators trained and saved!")


if __name__ == '__main__':
    train_spatial_models()