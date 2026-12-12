# Plan: scikit-learn Interpolation for Sun Distance per Location

## Data Overview
- **2,480 features** (hexagonal locations)
- **3 sun distance variants** per location:
  - `predios_{7,9,11,13,15}h_dist_sol_m` — buildings only (5 time points)
  - `predios_arvores_{7,9,11,13,15}h_dist_sol_m` — buildings + trees (5 time points)
  - `somente_arvores_dist_sol_m` — trees only (single value, not time-varying)

## Goal
Create a model for **each location** that maps **any time between 7h and 15h** → `predios_dist_sol_m` (buildings only sun distance).

## Why per-location models?
- Each location has different building geometry, orientation, density
- The sun distance curve shape varies by location (see examples below)
- Global model would lose local specificity

---

## Example Curve Shapes (buildings only)

| Location | 7h | 9h | 11h | 13h | 15h | Pattern |
|----------|-----|-----|------|------|------|---------|
| RODOLFO TEÓFILO | 57,698 | 72,796 | 83,971 | 75,647 | 60,361 | Symmetric peak at 11h |
| COCÓ | 6,572 | 7,241 | 7,366 | 7,244 | 6,486 | Flat peak 11-13h |
| EDSON QUEIROZ | 1,619 | 2,288 | 3,234 | 2,560 | 1,717 | Sharp peak at 11h |
| PARQUE IRACEMA | 43,610 | 48,518 | 53,150 | 48,837 | 43,121 | Symmetric peak at 11h |
| SIQUEIRA | 23,588 | 25,902 | 26,818 | 25,208 | 22,108 | Broad peak 11-13h |

**Key insight**: All curves are **unimodal** (single peak) around solar noon (11h-13h), roughly following solar elevation angle.

---

## Recommended Approach: Physics-Informed Spline Regression

### Option 1: Cubic Spline with Solar Elevation Feature (Recommended)
Transform time → solar elevation angle, fit cubic spline per location.

```python
# Solar elevation for Fortaleza, Brazil (~3.7°S, 38.5°W)
# Approximate: sin(elevation) = sin(lat)sin(dec) + cos(lat)cos(dec)cos(hour_angle)
# Simpler: use hour angle from solar noon (11h local ≈ solar noon)

from sklearn.preprocessing import SplineTransformer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline

# Per-location pipeline
def create_model(X_hours, y_dist):
    # X_hours: [7, 9, 11, 13, 15] → convert to radians from solar noon
    hour_angle = np.deg2rad((X_hours - 11) * 15)  # 15°/hour
    # Solar elevation proxy
    solar_elev = np.sin(np.deg2rad(90 - 3.7)) * np.cos(hour_angle)  # simplified
    
    model = make_pipeline(
        SplineTransformer(n_knots=4, degree=3, knots='quantile'),
        Ridge(alpha=1e-3)
    )
    model.fit(solar_elev.reshape(-1, 1), y_dist)
    return model
```

### Option 2: Parametric Solar Curve (Fewer parameters, more interpretable)
Fit a **shifted cosine** or **Gaussian** per location:

```
dist(t) = A * cos(ω * (t - t_peak)) + B
```
or
```
dist(t) = A * exp(-(t - μ)² / (2σ²)) + B
```

4-5 parameters per location, fit with `scipy.optimize.curve_fit` or sklearn.

### Option 3: Cubic Hermite Spline (Exact interpolation at known points)
Use `scipy.interpolate.CubicHermiteSpline` or `PchipInterpolator` for monotonicity preservation.

---

## Implementation Plan

### Step 1: Data Extraction & Validation
```python
def extract_location_data(geojson_path):
    """Extract (hours, distances) arrays for each feature."""
    hours = np.array([7, 9, 11, 13, 15], dtype=float)
    locations = []
    for feat in data['features']:
        props = feat['properties']
        y = np.array([
            props['predios_7h_dist_sol_m'],
            props['predios_9h_dist_sol_m'],
            props['predios_11h_dist_sol_m'],
            props['predios_13h_dist_sol_m'],
            props['predios_15h_dist_sol_m'],
        ])
        locations.append({
            'id': props['id'],
            'nome': props['nome'],
            'hours': hours,
            'distances': y,
            'geometry': feat['geometry']
        })
    return locations
```

### Step 2: Model Selection & Fitting
```python
def fit_location_model(hours, distances, method='spline'):
    """Fit interpolation model for one location."""
    if method == 'spline':
        # Physics-informed: use solar elevation as feature
        hour_angle = np.deg2rad((hours - 11) * 15)
        lat = np.deg2rad(-3.717)  # Fortaleza latitude
        # Solar declination ≈ 0 for equinox (use average)
        decl = 0
        solar_elev = np.arcsin(np.sin(lat)*np.sin(decl) + np.cos(lat)*np.cos(decl)*np.cos(hour_angle))
        
        model = make_pipeline(
            SplineTransformer(n_knots=4, degree=3),
            Ridge(alpha=1e-3)
        )
        model.fit(solar_elev.reshape(-1, 1), distances)
        return {'type': 'spline', 'model': model, 'lat': lat}
    
    elif method == 'cosine':
        # Fit: A*cos(ω*(t-t_peak)) + B
        # ω = 2π/24 (daily cycle), but we only model 7-15h
        from scipy.optimize import curve_fit
        def cos_model(t, A, t_peak, B):
            return A * np.cos(2*np.pi/24 * (t - t_peak)) + B
        
        popt, _ = curve_fit(cos_model, hours, distances, 
                           p0=[distances.max()-distances.min(), 11, distances.min()])
        return {'type': 'cosine', 'params': popt}
    
    elif method == 'pchip':
        # Shape-preserving (monotonic between points)
        from scipy.interpolate import PchipInterpolator
        interp = PchipInterpolator(hours, distances)
        return {'type': 'pchip', 'interpolator': interp}
```

### Step 3: Batch Processing & Storage
```python
def process_all_locations(geojson_path, output_path):
    locations = extract_location_data(geojson_path)
    models = {}
    
    for loc in locations:
        model = fit_location_model(loc['hours'], loc['distances'], method='spline')
        models[loc['id']] = {
            'model': model,
            'nome': loc['nome'],
            'hours': loc['hours'],
            'distances': loc['distances']
        }
        
        # Validate: predict at known hours, check RMSE
        preds = predict(model, loc['hours'])
        rmse = np.sqrt(np.mean((preds - loc['distances'])**2))
        models[loc['id']]['train_rmse'] = rmse
    
    # Save models (joblib or custom JSON with params)
    save_models(models, output_path)
    return models
```

### Step 4: Prediction API
```python
def predict_sun_distance(model_dict, location_id, hour):
    """Predict sun distance for any hour 7-15."""
    model_info = model_dict[location_id]
    model = model_info['model']
    
    # Convert hour to solar elevation
    hour_angle = np.deg2rad((hour - 11) * 15)
    lat = model_info.get('lat', np.deg2rad(-3.717))
    decl = 0  # or compute for date
    solar_elev = np.arcsin(np.sin(lat)*np.sin(decl) + np.cos(lat)*np.cos(decl)*np.cos(hour_angle))
    
    if model_info['type'] == 'spline':
        return model.predict([[solar_elev]])[0]
    elif model_info['type'] == 'cosine':
        A, t_peak, B = model_info['params']
        return A * np.cos(2*np.pi/24 * (hour - t_peak)) + B
    elif model_info['type'] == 'pchip':
        return float(model_info['interpolator'](hour))
```

---

## Model Comparison & Selection

| Method | Params/Loc | Pros | Cons |
|--------|-----------|------|------|
| **Cubic Spline (solar elev)** | ~4-6 | Physics-informed, smooth, extrapolates reasonably | Slight overfit risk at edges |
| **Cosine fit** | 3 | Interpretable, guaranteed unimodal, few params | Assumes perfect cosine shape |
| **PCHIP** | 5 (knots) | Exact at known points, monotonic, no overshoot | Not differentiable at knots, no physics |

**Recommendation**: **Cubic Spline with Solar Elevation** — best balance of physical realism, smoothness, and generalization.

---

## Output Format Options

### Option A: Save model coefficients (compact)
```json
{
  "location_id": 0,
  "nome": "RODOLFO TEÓFILO",
  "method": "spline_solar",
  "spline_coeffs": [...],
  "knots": [...],
  "ridge_alpha": 1e-3,
  "train_rmse": 123.4
}
```

### Option B: Pre-compute lookup table (fastest runtime)
```json
{
  "location_id": 0,
  "nome": "RODOLFO TEÓFILO",
  "hourly_distances": {
    "7.0": 57697.5, "7.5": 65234.1, ..., "15.0": 60361.3
  }
}
```

### Option C: Save full sklearn pipeline (joblib)
- Larger file but exact model reproduction
- Use `joblib.dump(model, 'loc_0_model.joblib')`

---

## Validation Strategy

1. **Leave-one-out cross-validation** per location (5 points → 5 folds)
2. **Metrics**: RMSE, MAE, max absolute error
3. **Visual inspection**: Plot predicted vs actual for random sample of 50 locations
4. **Edge behavior**: Check predictions at 6.5h and 15.5h for reasonableness

---

## Dependencies
```bash
pip install scikit-learn scipy numpy joblib geopandas
```

---

## Files to Create

1. `satellites/train_interpolation.py` — Main training script
2. `satellites/interpolation_models.py` — Model classes & prediction API
3. `satellites/models/` — Output directory for saved models
4. `satellites/validate_interpolation.py` — Validation & visualization

---

## Next Steps
1. Confirm which sun distance variant(s) to model (buildings only? buildings+trees?)
2. Choose output format (coefficients vs lookup table vs joblib)
3. Run training on sample of 10 locations first to validate approach
4. Full batch training on all 2,480 locations