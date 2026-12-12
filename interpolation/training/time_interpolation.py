#!/usr/bin/env python3
"""
Train per-location spline interpolation models for sun distance.

Outputs spline coefficients as JSON for both:
- predios (buildings only)
- predios_arvores (buildings + trees)

Uses solar elevation as the feature (physics-informed).
"""

import json
import math
import numpy as np
from pathlib import Path
from sklearn.preprocessing import SplineTransformer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
import joblib


# Fortaleza, Brazil coordinates
LATITUDE_DEG = -3.717
LONGITUDE_DEG = -38.543
LATITUDE_RAD = np.deg2rad(LATITUDE_DEG)

# Solar noon in Fortaleza (local time) - approximately 11:30 due to longitude
# Fortaleza is at ~38.5°W, which is ~2.57 hours west of Greenwich
# But Brazil uses UTC-3, so solar noon ≈ 12:00 - (38.5/15) + 3 = 11:26
# Let's use 11.5 as a good approximation
SOLAR_NOON_HOUR = 11.5

# Hours with data (odd hours 7-15)
KNOWN_HOURS = np.array([7, 9, 11, 13, 15], dtype=float)

# Solar declination angle (use 0 for equinox / annual average)
# Could be made date-dependent later
SOLAR_DECLINATION_RAD = 0.0


def hour_to_solar_elevation(hours: np.ndarray, solar_noon: float = SOLAR_NOON_HOUR) -> np.ndarray:
    """
    Convert clock hours to solar elevation angle (radians).

    Solar elevation = arcsin(sin(lat)sin(dec) + cos(lat)cos(dec)cos(hour_angle))
    where hour_angle = 15° * (hour - solar_noon)
    Solar noon in Fortaleza ≈ 11:30 local time.
    """
    # Hour angle: 15 degrees per hour from solar noon
    hour_angle_deg = (hours - solar_noon) * 15
    hour_angle_rad = np.deg2rad(hour_angle_deg)

    # Solar elevation formula
    sin_elev = (np.sin(LATITUDE_RAD) * np.sin(SOLAR_DECLINATION_RAD) +
                np.cos(LATITUDE_RAD) * np.cos(SOLAR_DECLINATION_RAD) * np.cos(hour_angle_rad))

    # Clamp to [-1, 1] for numerical safety
    sin_elev = np.clip(sin_elev, -1.0, 1.0)

    return np.arcsin(sin_elev)


def create_spline_model(n_knots: int = 4, degree: int = 3, alpha: float = 1e-3):
    """Create a spline + Ridge regression pipeline."""
    return make_pipeline(
        SplineTransformer(n_knots=n_knots, degree=degree, knots='quantile'),
        Ridge(alpha=alpha, fit_intercept=True)
    )


def extract_location_data(geojson_path: str, variant: str) -> list:
    """
    Extract (hours, distances) for each location.

    variant: 'predios' or 'predios_arvores'
    Skips locations with None/missing values.
    """
    with open(geojson_path) as f:
        data = json.load(f)

    locations = []
    skipped = 0
    prefix = f'{variant}_'

    for feat in data['features']:
        props = feat['properties']

        # Extract distances for 7, 9, 11, 13, 15h
        distances = []
        valid = True
        for h in [7, 9, 11, 13, 15]:
            key = f'{prefix}{h}h_dist_sol_m'
            if key not in props:
                raise KeyError(f"Missing key {key} in feature {props.get('id', 'unknown')}")
            v = props[key]
            if v is None or (isinstance(v, float) and math.isnan(v)):
                valid = False
                break
            distances.append(v)

        if not valid:
            skipped += 1
            continue

        locations.append({
            'id': props['id'],
            'nome': props['nome'],
            'hours': KNOWN_HOURS.copy(),
            'distances': np.array(distances, dtype=float),
            'geometry': feat['geometry']
        })

    if skipped > 0:
        print(f"  Skipped {skipped} locations with missing data")

    return locations


def fit_location_model(hours: np.ndarray, distances: np.ndarray,
                       n_knots: int = 4, alpha: float = 1e-3,
                       solar_noon: float = SOLAR_NOON_HOUR) -> dict:
    """
    Fit spline model for a single location.

    Returns dict with model coefficients and metadata.
    """
    # Convert hours to solar elevation
    solar_elev = hour_to_solar_elevation(hours, solar_noon=solar_noon).reshape(-1, 1)

    # Create and fit model
    model = create_spline_model(n_knots=n_knots, alpha=alpha)
    model.fit(solar_elev, distances)

    # Extract spline transformer and ridge coefficients
    spline_transformer = model.named_steps['splinetransformer']
    ridge = model.named_steps['ridge']

    # Get knots and coefficients
    knots = spline_transformer.bsplines_[0].t  # knot vector
    coeffs = ridge.coef_  # spline coefficients
    intercept = ridge.intercept_

    # Predict at training points for validation
    train_pred = model.predict(solar_elev)
    train_rmse = float(np.sqrt(np.mean((train_pred - distances) ** 2)))
    train_mae = float(np.mean(np.abs(train_pred - distances)))
    max_error = float(np.max(np.abs(train_pred - distances)))

    return {
        'method': 'cubic_spline_solar_elevation',
        'n_knots': n_knots,
        'degree': 3,
        'ridge_alpha': alpha,
        'knots': knots.tolist(),
        'coefficients': coeffs.tolist(),
        'intercept': float(intercept),
        'latitude_deg': LATITUDE_DEG,
        'solar_noon_hour': solar_noon,
        'train_rmse': train_rmse,
        'train_mae': train_mae,
        'max_train_error': max_error,
        'n_training_points': len(hours)
    }


def predict_from_coeffs(model_dict: dict, hours: np.ndarray) -> np.ndarray:
    """
    Reconstruct predictions from saved coefficients.
    Useful for validation without sklearn at runtime.
    """
    from scipy.interpolate import BSpline

    knots = np.array(model_dict['knots'])
    coeffs = np.array(model_dict['coefficients'])
    intercept = model_dict['intercept']
    degree = model_dict['degree']
    solar_noon = model_dict.get('solar_noon_hour', SOLAR_NOON_HOUR)

    # Create BSpline object
    spline = BSpline(knots, coeffs, degree)

    # Convert hours to solar elevation
    solar_elev = hour_to_solar_elevation(hours, solar_noon=solar_noon)

    # Evaluate spline + intercept
    return spline(solar_elev) + intercept


def process_variant(geojson_path: str, variant: str, output_dir: Path,
                    n_knots: int = 4, alpha: float = 1e-3) -> dict:
    """Process all locations for one variant."""
    print(f"\n{'='*60}")
    print(f"Processing variant: {variant}")
    print(f"{'='*60}")

    locations = extract_location_data(geojson_path, variant)
    print(f"Loaded {len(locations)} locations")

    results = {
        'variant': variant,
        'metadata': {
            'latitude_deg': LATITUDE_DEG,
            'longitude_deg': LONGITUDE_DEG,
            'solar_noon_hour': SOLAR_NOON_HOUR,
            'solar_declination_rad': SOLAR_DECLINATION_RAD,
            'known_hours': KNOWN_HOURS.tolist(),
            'n_knots': n_knots,
            'spline_degree': 3,
            'ridge_alpha': alpha,
            'n_locations': len(locations)
        },
        'locations': []
    }

    rmse_values = []
    mae_values = []

    for i, loc in enumerate(locations):
        if i % 200 == 0:
            print(f"  Fitting location {i+1}/{len(locations)}...")

        model_dict = fit_location_model(
            loc['hours'], loc['distances'],
            n_knots=n_knots, alpha=alpha
        )

        # Add location metadata
        model_dict['location_id'] = loc['id']
        model_dict['nome'] = loc['nome']

        # Validate using reconstructed spline (independent of sklearn)
        val_pred = predict_from_coeffs(model_dict, loc['hours'])
        val_rmse = float(np.sqrt(np.mean((val_pred - loc['distances']) ** 2)))
        model_dict['val_rmse'] = val_rmse

        rmse_values.append(model_dict['train_rmse'])
        mae_values.append(model_dict['train_mae'])

        results['locations'].append(model_dict)

    # Summary stats
    results['metadata']['summary'] = {
        'train_rmse_mean': float(np.mean(rmse_values)),
        'train_rmse_std': float(np.std(rmse_values)),
        'train_rmse_max': float(np.max(rmse_values)),
        'train_mae_mean': float(np.mean(mae_values)),
        'train_mae_max': float(np.max(mae_values))
    }

    print(f"\n  Summary for {variant}:")
    print(f"    Train RMSE: {results['metadata']['summary']['train_rmse_mean']:.2f} ± {results['metadata']['summary']['train_rmse_std']:.2f} (max: {results['metadata']['summary']['train_rmse_max']:.2f})")
    print(f"    Train MAE:  {results['metadata']['summary']['train_mae_mean']:.2f} ± {np.std(mae_values):.2f} (max: {results['metadata']['summary']['train_mae_max']:.2f})")

    return results


def save_results(results: dict, output_path: Path):
    """Save results as JSON."""
    # Convert numpy types to Python types for JSON serialization
    def convert(obj):
        if isinstance(obj, (np.integer, np.floating)):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {k: convert(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [convert(v) for v in obj]
        return obj

    results = convert(results)

    with open(output_path, 'w') as f:
        json.dump(results, f, separators=(',', ':'))

    print(f"  Saved to {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")


def main():
    geojson_path = '../satellites/data/sat_hex_sun.geojson'
    output_dir = Path('../interpolation/models')
    output_dir.mkdir(parents=True, exist_ok=True)

    # Hyperparameters (tuned for 5 data points)
    N_KNOTS = 4
    ALPHA = 1e-3

    # Process both variants
    for variant in ['predios', 'predios_arvores']:
        results = process_variant(geojson_path, variant, output_dir, N_KNOTS, ALPHA)

        output_path = output_dir / f'spline_coeffs_{variant}.json'
        save_results(results, output_path)

        # Also save joblib for exact reproduction
        joblib_path = output_dir / f'models_{variant}.joblib'
        # Save minimal info needed to reconstruct
        joblib_data = {
            'variant': variant,
            'models': {loc['location_id']: {
                'knots': loc['knots'],
                'coefficients': loc['coefficients'],
                'intercept': loc['intercept'],
                'degree': loc['degree'],
                'nome': loc['nome']
            } for loc in results['locations']},
            'metadata': results['metadata']
        }
        joblib.dump(joblib_data, joblib_path)
        print(f"  Also saved joblib to {joblib_path}")

    print("\n✓ Training complete!")


if __name__ == '__main__':
    main()