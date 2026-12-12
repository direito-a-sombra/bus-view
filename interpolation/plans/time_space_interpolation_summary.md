# Spatial-Temporal Interpolation for Sun Distance

## Overview

Two approaches for interpolating at arbitrary (lon, lat, hour):

| Approach | Accuracy at Known Locations | Spatial Smoothness | Best For |
|----------|----------------------------|-------------------|----------|
| **IDW (Inverse Distance Weighting)** | Perfect match | Excellent | Production use |
| **RBF on Coefficients** | Poor | Poor | Not recommended |

## Recommended: IDW Interpolation

### How It Works

1. **Per-location splines** trained on 5 time points (7, 9, 11, 13, 15h) using solar elevation
2. **KD-tree** on 2,237 hexagon centroids for fast neighbor search
3. **At query (lon, lat, hour)**:
   - Find k=6 nearest hexagon centers
   - Get per-location predictions at query hour
   - Weight by inverse distance² (IDW)

### Performance

| Metric | Value |
|--------|-------|
| **At known locations** | Exact match (RMSE = per-location model ~180m median) |
| **Spatial interpolation** | Smooth transitions between hexagons |
| **Query speed** | ~0.5ms per prediction (k=6) |
| **Memory** | ~50 MB (centroids + per-location models) |

### Files

```
interpolation/
├── models/
│   ├── spline_coeffs_predios.json           # Per-location splines (buildings)
│   ├── spline_coeffs_predios_arvores.json   # Per-location splines (buildings+trees)
│   ├── idw_interpolator_predios.joblib      # IDW interpolator (buildings)
│   └── idw_interpolator_predios_arvores.joblib # IDW interpolator (buildings+trees)
├── spatial_interpolation.py      # RBF approach (not recommended)
├── idw_interpolation.py          # IDW approach (recommended)
└── interpolation_utils.py        # Per-location model loader
```

## Usage

### Python

```python
from idw_interpolation import SpatialTemporalInterpolator

# Load interpolator
interp = SpatialTemporalInterpolator(
    'models/spline_coeffs_predios.json',
    'satellites/data/sat_hex_sun.geojson',
    k=6, power=2.0
)

# Single prediction
distance = interp.predict(-38.55, -3.75, 10.5)  # 10:30 AM

# With uncertainty
distance, uncertainty = interp.predict_with_uncertainty(-38.55, -3.75, 10.5)

# Batch prediction
lons = np.array([-38.55, -38.54, -38.53])
lats = np.array([-3.75, -3.75, -3.75])
hours = np.array([10.5, 10.5, 10.5])
distances = interp.predict_batch(lons, lats, hours)
```

### JavaScript (Frontend)

Two options:

**Option 1: Pre-computed lookup table** (fastest, ~800 KB)
```javascript
// Load predios_lookup_0.5h.json or predios_arvores_lookup_0.5h.json
const response = await fetch('/models/predios_lookup_0.5h.json');
const data = await response.json();

// Simple lookup by hexagon ID
function getSunDistance(hexagonId, hour) {
  const loc = data.locations[hexagonId];
  if (!loc) return null;
  
  const idx = Math.round((hour - 7) / 0.5);
  return loc.distances[idx];
}

// Spatial interpolation: find nearest hexagon center
// (requires centroid lookup table)
```

**Option 2: WebAssembly / API endpoint** (recommended for true spatial interpolation)
```javascript
// Call backend API with (lon, lat, hour)
// Backend runs IDW interpolation
const response = await fetch('/api/sun-distance', {
  method: 'POST',
  body: JSON.stringify({ lon: -38.55, lat: -3.75, hour: 10.5 })
});
const { distance, uncertainty } = await response.json();
```

## Hyperparameters

| Parameter | Default | Effect |
|-----------|---------|--------|
| `k` | 6 | Number of nearest neighbors |
| `power` | 2.0 | IDW power (higher = more local) |

**Recommended**: `k=6`, `power=2.0` - balances smoothness and locality

### Tuning Notes

- **k=1**: Nearest neighbor only (discontinuous)
- **k=3-6**: Good balance (recommended)
- **k=10+**: Over-smoothing
- **power=1**: Linear decay
- **power=2**: Quadratic decay (recommended)
- **power=3+**: Very local, sharp transitions

## Uncertainty Quantification

The `predict_with_uncertainty()` method returns weighted standard deviation:

```python
distance, uncertainty = interp.predict_with_uncertainty(lon, lat, hour)
# uncertainty ≈ typical spread among k nearest predictions
```

- Low uncertainty: query point near a hexagon center
- High uncertainty: query point between very different hexagons, or near edge

## Architecture

```
┌─────────────────────────────────────────────────────┐
│                 Query (lon, lat, hour)              │
└─────────────────────┬───────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────┐
│              KD-Tree: k=6 nearest centroids         │
└─────────────────────┬───────────────────────────────┘
                      │
        ┌─────────────┼─────────────┐
        ▼             ▼             ▼
   ┌────────┐    ┌────────┐    ┌────────┐
   │ Loc A  │    │ Loc B  │    │ Loc C  │  ... (k=6)
   │ Spline │    │ Spline │    │ Spline │
   └───┬────┘    └───┬────┘    └───┬────┘
       │             │             │
       ▼             ▼             ▼
   pred_A(h)     pred_B(h)     pred_C(h)
       │             │             │
       └─────────────┼─────────────┘
                     ▼
            ┌─────────────────┐
            │  IDW Weighted   │
            │    Average      │
            └────────┬────────┘
                     ▼
            distance ± uncertainty
```

## Training New Models

```bash
# Retrain per-location splines (if GeoJSON updated)
cd interpolation
python train_interpolation.py

# Retrain IDW interpolators
python idw_interpolation.py
```

## Example Predictions

### At known hexagon centers (exact match)
```
Location 0 (RODOLFO TEÓFILO): centroid=(-38.5520, -3.7510)
  7h:  57,528 m  (actual: 57,698 m)
  9h:  72,122 m  (actual: 72,796 m)
  11h: 83,735 m  (actual: 83,971 m)
  13h: 76,195 m  (actual: 75,647 m)
  15h: 60,892 m  (actual: 60,361 m)
```

### Between locations (spatial interpolation)
```
Midpoint between 0 and 100: (-38.5148, -3.7542)
  7h:  34,378 m  (between 57,528 and 6,560)
  9h:  47,408 m  (between 72,122 and 7,196)
  11h: 54,495 m  (between 83,735 and 7,351)
  ± uncertainty: ~6,873 m (high - very different locations)
```

## Integration Notes

1. **Per-location models** are the ground truth - use directly when query matches a hexagon
2. **IDW interpolation** is for queries at arbitrary coordinates
3. **Uncertainty** helps UI show confidence (e.g., fade color when uncertainty high)
4. **Edge handling**: KD-tree returns nearest neighbors even outside convex hull

## Dependencies

```bash
pip install numpy scipy scikit-learn joblib
```