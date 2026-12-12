# Sombra Spline Interpolation Plan & Implementation

## Overview
Created per-location cubic spline interpolation models mapping time (7h–15h) → sun distance for 2,237 hexagonal locations in Fortaleza, Brazil.

## Data
- **Source**: `satellites/data/sat_hex_sun.geojson` (2,480 features)
- **Valid locations**: 2,237 (243 skipped due to None values)
- **Variants modeled**:
  - `predios` — buildings only
  - `predios_arvores` — buildings + trees

## Method: Physics-Informed Cubic Spline

### Feature Engineering
Transform clock hour → **solar elevation angle** using:
- Latitude: -3.717° (Fortaleza)
- Solar noon: 11:30 local time (not 12:00 due to longitude/timezone)
- Solar declination: 0 (equinox/annual average)

```
hour_angle = (hour - 11.5) × 15°
solar_elevation = arcsin(sin(lat)sin(dec) + cos(lat)cos(dec)cos(hour_angle))
```

### Model Architecture (per location)
```
SplineTransformer(n_knots=4, degree=3, knots='quantile') 
    → Ridge(alpha=1e-3, fit_intercept=True)
```
- 5 training points (7, 9, 11, 13, 15h) → 6 spline coefficients + intercept
- Physics-informed: solar elevation is the true driver, not clock hour
- Ridge regularization prevents overfitting with only 5 points

## Results

### Training Performance (predios)
| Metric | Mean | Median | 95th %ile | Max |
|--------|------|--------|-----------|-----|
| RMSE   | 287 m | 179 m | 908 m | 2,717 m |
| MAE    | 261 m | 162 m | 829 m | 2,482 m |

### Training Performance (predios_arvores)
| Metric | Mean | Median | 95th %ile | Max |
|--------|------|--------|-----------|-----|
| RMSE   | 278 m | 174 m | 892 m | 2,718 m |
| MAE    | 254 m | 157 m | 807 m | 2,483 m |

**Interpretation**: 95% of locations have RMSE < 908m. Median error ~180m is excellent given typical distances of 20,000–80,000m.

### Asymmetry Capture
Using solar noon = 11.5 correctly captures real-world asymmetry:
- RODOLFO TEÓFILO: 7h-15h actual diff = -2,664m, predicted = -3,364m
- SIQUEIRA: 7h-15h actual diff = +1,480m, predicted = +1,127m

## Output Files

### 1. Spline Coefficients (JSON) — Primary Artifact
- `satellites/models/spline_coeffs_predios.json` (1.5 MB)
- `satellites/models/spline_coeffs_predios_arvores.json` (1.5 MB)

**Structure**:
```json
{
  "variant": "predios",
  "metadata": {
    "latitude_deg": -3.717,
    "longitude_deg": -38.543,
    "solar_noon_hour": 11.5,
    "solar_declination_rad": 0.0,
    "known_hours": [7, 9, 11, 13, 15],
    "n_knots": 4,
    "spline_degree": 3,
    "ridge_alpha": 0.001,
    "n_locations": 2237,
    "summary": { "train_rmse_mean": 286.57, ... }
  },
  "locations": [
    {
      "location_id": "0",
      "nome": "RODOLFO TEÓFILO",
      "method": "cubic_spline_solar_elevation",
      "n_knots": 4,
      "degree": 3,
      "ridge_alpha": 0.001,
      "knots": [...],           // 10 knot positions
      "coefficients": [...],    // 6 spline coefficients
      "intercept": 71691.27,
      "solar_noon_hour": 11.5,
      "train_rmse": 1234.15,
      "val_rmse": 1234.15
    },
    ...
  ]
}
```

### 2. JavaScript Lookup Tables (0.5h steps)
- `satellites/models/predios_lookup_0.5h.json` (799 KB)
- `satellites/models/predios_arvores_lookup_0.5h.json` (802 KB)

**Structure**:
```json
{
  "variant": "predios",
  "metadata": { "hours": [7.0, 7.5, ..., 15.0], "hours_step": 0.5 },
  "locations": {
    "0": { "nome": "RODOLFO TEÓFILO", "distances": [57528, 55583, 60892, ...] },
    ...
  }
}
```

### 3. Joblib (Python Exact Reproduction)
- `satellites/models/models_predios.joblib`
- `satellites/models/models_predios_arvores.joblib`

## Usage

### Python (Runtime)
```python
from satellites.interpolation_utils import SplineInterpolator, load_model

# Load model
model = load_model('predios')  # or 'predios_arvores'

# Single prediction
distance = model.predict('0', 10.5)  # 10:30 AM for location 0

# Multiple predictions
hours = np.arange(7, 15.5, 0.5)
distances = model.predict_array('0', hours)

# Get all locations
for loc_id, nome in model.get_all_locations():
    print(loc_id, nome)
```

### JavaScript (Frontend)
```javascript
// Load lookup table
const response = await fetch('/models/predios_lookup_0.5h.json');
const data = await response.json();

// Get distances for location at specific hour
function getSunDistance(locationId, hour) {
  const loc = data.locations[locationId];
  if (!loc) return null;
  
  const hourIndex = Math.round((hour - 7) / 0.5);
  if (hourIndex < 0 || hourIndex >= loc.distances.length) return null;
  
  return loc.distances[hourIndex];
}

// Or interpolate between steps
function getSunDistanceInterpolated(locationId, hour) {
  const loc = data.locations[locationId];
  if (!loc) return null;
  
  const idx = (hour - 7) / 0.5;
  const i = Math.floor(idx);
  const t = idx - i;
  
  if (i < 0) return loc.distances[0];
  if (i >= loc.distances.length - 1) return loc.distances[loc.distances.length - 1];
  
  return loc.distances[i] * (1 - t) + loc.distances[i + 1] * t;
}
```

## Files Created

| File | Purpose |
|------|---------|
| `satellites/train_interpolation.py` | Training script |
| `satellites/interpolation_utils.py` | Python runtime utility |
| `satellites/models/spline_coeffs_predios.json` | Spline coefficients (predios) |
| `satellites/models/spline_coeffs_predios_arvores.json` | Spline coefficients (predios_arvores) |
| `satellites/models/predios_lookup_0.5h.json` | JS lookup table (predios) |
| `satellites/models/predios_arvores_lookup_0.5h.json` | JS lookup table (predios_arvores) |
| `satellites/models/models_predios.joblib` | Python joblib (predios) |
| `satellites/models/models_predios_arvores.joblib` | Python joblib (predios_arvores) |

## Dependencies
```bash
pip install numpy scikit-learn scipy joblib
```

## Future Improvements
1. **Date-dependent solar declination** — Currently uses 0 (equinox). Could add day-of-year parameter.
2. **Per-location solar noon tuning** — Some locations might benefit from slightly different solar noon.
3. **Cross-validation** — Currently only training error. Could do leave-one-out for better validation.
4. **Uncertainty quantification** — Add prediction intervals via bootstrap or Bayesian ridge.