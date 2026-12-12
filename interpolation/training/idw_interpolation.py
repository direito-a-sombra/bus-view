#!/usr/bin/env python3
"""
Spatial-temporal interpolation using IDW (Inverse Distance Weighting)
on per-location model predictions.

This leverages the accurate per-location spline models and interpolates
their predictions spatially at query time.
"""

import joblib
import json
import numpy as np
from pathlib import Path
from scipy.spatial import cKDTree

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


class SpatialTemporalInterpolator:
    """
    Interpolates sun distance at any (lon, lat, hour) by:
    1. Finding k nearest hexagon centers
    2. Getting per-location model predictions at query hour
    3. Weighting by inverse distance
    """

    def __init__(self, coeffs_path: str, geojson_path: str = None,
                 k: int = 6, power: float = 2.0):
        """
        Args:
            coeffs_path: Path to spline_coeffs_*.json
            geojson_path: Path to original GeoJSON (for centroids)
            k: Number of nearest neighbors to use
            power: Power for IDW (higher = more local)
        """
        from .interpolation_utils import SplineInterpolator

        # Load per-location model
        self.per_loc_model = SplineInterpolator(coeffs_path)
        self.variant = self.per_loc_model.variant
        self.metadata = self.per_loc_model.metadata
        self.solar_noon = self.per_loc_model.solar_noon

        self.k = k
        self.power = power

        # Load centroids and build KD-tree
        if geojson_path is None:
            geojson_path = Path(coeffs_path).parent.parent.parent / 'satellites/data/sat_hex_sun.geojson'

        self.centroids, self.location_ids = self._load_centroids(geojson_path)
        self.kdtree = cKDTree(self.centroids)

        print(f"Loaded {self.variant}: {len(self.location_ids)} locations")
        print(f"IDW: k={k}, power={power}")
        print(f"Centroids range: lon [{self.centroids[:,0].min():.4f}, {self.centroids[:,0].max():.4f}], "
              f"lat [{self.centroids[:,1].min():.4f}, {self.centroids[:,1].max():.4f}]")

    def _load_centroids(self, geojson_path: str):
        """Load centroids for all valid locations."""
        with open(geojson_path) as f:
            geojson = json.load(f)

        # Build lookup: location_id -> centroid
        centroid_lookup = {}
        for feat in geojson['features']:
            loc_id = str(feat['properties']['id'])
            centroid_lookup[loc_id] = polygon_centroid(feat['geometry']['coordinates'])

        # Extract in same order as per_loc_model
        centroids = []
        location_ids = []

        for loc_id, loc_data in self.per_loc_model.models.items():
            if loc_id in centroid_lookup:
                centroids.append(centroid_lookup[loc_id])
                location_ids.append(loc_id)
            else:
                print(f"Warning: No centroid for location {loc_id}")

        return np.array(centroids), location_ids

    def _idw_weights(self, distances):
        """Compute IDW weights from distances."""
        # Avoid division by zero
        distances = np.maximum(distances, 1e-10)
        weights = 1.0 / (distances ** self.power)
        return weights / weights.sum()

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
        # Find k nearest neighbors
        query_point = np.array([lon, lat])
        distances, indices = self.kdtree.query(query_point, k=self.k)

        # Get predictions from per-location models
        predictions = []
        for idx in indices:
            loc_id = self.location_ids[idx]
            pred = self.per_loc_model.predict(loc_id, hour)
            predictions.append(pred)

        predictions = np.array(predictions)

        # Weighted average
        weights = self._idw_weights(distances)
        return float(np.sum(weights * predictions))

    def predict_with_uncertainty(self, lon: float, lat: float, hour: float) -> tuple:
        """
        Predict with uncertainty estimate (weighted std).

        Returns:
            (prediction, uncertainty)
        """
        query_point = np.array([lon, lat])
        distances, indices = self.kdtree.query(query_point, k=self.k)

        predictions = []
        for idx in indices:
            loc_id = self.location_ids[idx]
            pred = self.per_loc_model.predict(loc_id, hour)
            predictions.append(pred)

        predictions = np.array(predictions)
        weights = self._idw_weights(distances)

        pred = np.sum(weights * predictions)
        # Weighted standard deviation as uncertainty
        uncertainty = np.sqrt(np.sum(weights * (predictions - pred) ** 2))

        return float(pred), float(uncertainty)

    def predict_batch(self, lons: np.ndarray, lats: np.ndarray, hours: np.ndarray) -> np.ndarray:
        """Batch prediction."""
        n = len(lons)
        preds = np.zeros(n)

        for i in range(n):
            preds[i] = self.predict(lons[i], lats[i], hours[i])

        return preds

    def save(self, output_path: str):
        """Save to joblib."""
        save_data = {
            'variant': self.variant,
            'centroids': self.centroids,
            'location_ids': self.location_ids,
            'k': self.k,
            'power': self.power,
            'solar_noon': self.solar_noon,
            'metadata': self.metadata,
            'per_loc_model_path': self.per_loc_model.__dict__.get('_model_path', 'unknown')
        }
        joblib.dump(save_data, output_path)
        print(f"Saved IDW interpolator to {output_path}")

    @classmethod
    def load(cls, path: str, coeffs_path: str = None):
        """Load saved IDW interpolator."""
        data = joblib.load(path)

        # Need the per-location model
        if coeffs_path is None:
            # Try to infer
            coeffs_path = Path(path).parent / f'spline_coeffs_{data["variant"]}.json'

        obj = cls(str(coeffs_path))
        obj.k = data['k']
        obj.power = data['power']
        obj.kdtree = cKDTree(obj.centroids)

        print(f"Loaded IDW interpolator for {obj.variant}")
        return obj


def train_idw_models(coeffs_dir: str = None, geojson_path: str = None,
                     output_dir: str = None,
                     k: int = 6, power: float = 2.0):
    """Train IDW interpolators for both variants."""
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
        output_path = output_dir / f'idw_interpolator_{variant}.joblib'

        print(f"\n{'='*60}")
        print(f"Training IDW interpolator: {variant}")
        print(f"{'='*60}")

        interpolator = SpatialTemporalInterpolator(
            str(coeffs_path),
            str(geojson_path),
            k=k,
            power=power
        )

        interpolator.save(str(output_path))

    print("\n✓ IDW interpolators trained and saved!")


if __name__ == '__main__':
    train_idw_models()