/**
 * Sun Distance Spatial-Temporal Interpolator for JavaScript
 *
 * Port of Python IDW interpolation:
 * 1. Loads per-location cubic spline coefficients (knots, coeffs, intercept)
 * 2. Builds KD-tree on hexagon centroids
 * 3. At query (lon, lat, hour):
 *    - Find k nearest neighbors
 *    - Evaluate each location's spline at query hour (via solar elevation)
 *    - Weight by inverse distance^power
 *
 * Usage:
 *   import { SunDistanceInterpolator } from './sun-distance-interpolator.js';
 *   const interpolator = await SunDistanceInterpolator.load({
 *     coeffsUrl: '/models/spline_coeffs_predios.json',
 *     centroidsUrl: '/models/centroids.json'
 *   });
 *   const { distance, uncertainty } = interpolator.predict(-38.55, -3.75, 10.5);
 */

// ============================================================================
// Configuration (match Python defaults)
// ============================================================================
const LATITUDE_DEG = -3.717;
const LATITUDE_RAD = LATITUDE_DEG * Math.PI / 180;
const SOLAR_DECLINATION_RAD = 0.0;
const SOLAR_NOON_HOUR = 11.5;
const DEFAULT_K = 6;
const DEFAULT_POWER = 2.0;

// ============================================================================
// Utility: KD-Tree for nearest neighbor search
// ============================================================================

class KDTree {
  constructor(points) {
    // points: [[lon, lat], ...]
    this.points = points;
    this.dim = 2;
    this.root = this._build(points.map((p, i) => ({ point: p, index: i })), 0);
  }

  _build(points, depth) {
    if (points.length === 0) return null;

    const axis = depth % this.dim;
    points.sort((a, b) => a.point[axis] - b.point[axis]);
    const median = Math.floor(points.length / 2);

    return {
      point: points[median].point,
      index: points[median].index,
      axis,
      left: this._build(points.slice(0, median), depth + 1),
      right: this._build(points.slice(median + 1), depth + 1)
    };
  }

  // Find k nearest neighbors to query point
  query(queryPoint, k) {
    const best = [];

    const search = (node) => {
      if (!node) return;

      const dist = this._squaredDistance(queryPoint, node.point);

      // Insert into best array (max-heap behavior via sort)
      if (best.length < k) {
        best.push({ dist, index: node.index });
        best.sort((a, b) => b.dist - a.dist);
      } else if (dist < best[0].dist) {
        best[0] = { dist, index: node.index };
        best.sort((a, b) => b.dist - a.dist);
      }

      const axis = node.axis;
      const diff = queryPoint[axis] - node.point[axis];

      // Search near side first
      if (diff < 0) {
        search(node.left);
        if (diff * diff < best[0].dist) search(node.right);
      } else {
        search(node.right);
        if (diff * diff < best[0].dist) search(node.left);
      }
    };

    search(this.root);
    // Sort by distance ascending
    best.sort((a, b) => a.dist - b.dist);
    return {
      distances: best.map(b => Math.sqrt(b.dist)),
      indices: best.map(b => b.index)
    };
  }

  _squaredDistance(a, b) {
    const dx = a[0] - b[0];
    const dy = a[1] - b[1];
    return dx * dx + dy * dy;
  }
}

// ============================================================================
// B-Spline Evaluation (matches scipy.interpolate.BSpline)
// ============================================================================

function bsplineEvaluate(knots, coeffs, degree, x) {
  // Find knot span: span such that knots[span] <= x < knots[span+1]
  // Valid span range: degree <= span <= len(knots) - degree - 2
  // For x at right boundary, clamp to max span
  const n = knots.length - degree - 1;
  let span = degree;
  while (span < n && knots[span + 1] <= x) {
    span++;
  }
  if (span >= n) span = n - 1; // clamp at right boundary

  // De Boor's algorithm: start with degree+1 coefficients
  const d = coeffs.slice(span - degree, span + 1);

  for (let r = 1; r <= degree; r++) {
    for (let i = degree; i >= r; i--) {
      const alpha = (x - knots[span - degree + i]) /
                    (knots[span + 1 + i - r] - knots[span - degree + i]);
      d[i] = (1 - alpha) * d[i - 1] + alpha * d[i];
    }
  }

  return d[degree];
}

// ============================================================================
// Solar Elevation Calculation
// ============================================================================

function hourToSolarElevation(hour, solarNoon = SOLAR_NOON_HOUR) {
  const hourAngleDeg = (hour - solarNoon) * 15;
  const hourAngleRad = hourAngleDeg * Math.PI / 180;

  const sinElev = Math.sin(LATITUDE_RAD) * Math.sin(SOLAR_DECLINATION_RAD) +
                  Math.cos(LATITUDE_RAD) * Math.cos(SOLAR_DECLINATION_RAD) * Math.cos(hourAngleRad);

  const clamped = Math.max(-1, Math.min(1, sinElev));
  return Math.asin(clamped);
}

// ============================================================================
// Per-Location Spline Model
// ============================================================================

class LocationSpline {
  constructor(data) {
    this.locationId = data.location_id;
    this.nome = data.nome;
    this.knots = data.knots;
    this.coeffs = data.coefficients;
    this.intercept = data.intercept;
    this.degree = data.degree;
  }

  predict(hour, solarNoon = SOLAR_NOON_HOUR) {
    const solarElev = hourToSolarElevation(hour, solarNoon);
    const splineVal = bsplineEvaluate(this.knots, this.coeffs, this.degree, solarElev);
    return splineVal + this.intercept;
  }
}

// ============================================================================
// Main Interpolator Class
// ============================================================================

export class SunDistanceInterpolator {
  constructor(locations, centroids, metadata) {
    this.locations = locations; // Map<locationId, LocationSpline>
    this.centroids = centroids; // [ [lon, lat], ... ] aligned with locationIds
    this.locationIds = Array.from(locations.keys());
    this.metadata = metadata;
    this.solarNoon = metadata.solar_noon_hour || SOLAR_NOON_HOUR;

    // Build KD-tree
    this.kdtree = new KDTree(this.centroids);

    // Default hyperparameters
    this.k = DEFAULT_K;
    this.power = DEFAULT_POWER;
  }

  static async load({ coeffsUrl, centroidsUrl }) {
    // Load spline coefficients JSON
    const response = await fetch(coeffsUrl);
    if (!response.ok) throw new Error(`Failed to load ${coeffsUrl}: ${response.status}`);
    const data = await response.json();

    // Build location splines
    const locations = new Map();
    const locationIds = [];

    for (const loc of data.locations) {
      const spline = new LocationSpline(loc);
      locations.set(loc.location_id, spline);
      locationIds.push(loc.location_id);
    }

    // Load centroids from separate JSON file
    const centroidsResponse = await fetch(centroidsUrl);
    if (!centroidsResponse.ok) throw new Error(`Failed to load ${centroidsUrl}: ${centroidsResponse.status}`);
    const centroidLookup = await centroidsResponse.json();

    // Align centroids with location IDs
    const centroids = [];
    for (const locId of locationIds) {
      if (centroidLookup[locId]) {
        centroids.push(centroidLookup[locId]);
      } else {
        console.warn(`No centroid for location ${locId}`);
      }
    }

    return new SunDistanceInterpolator(locations, centroids, data.metadata);
  }

  setParams(k, power) {
    this.k = k;
    this.power = power;
  }

  predict(lon, lat, hour) {
    const { distance, uncertainty } = this.predictWithUncertainty(lon, lat, hour);
    return { distance, uncertainty };
  }

  predictWithUncertainty(lon, lat, hour) {
    // Find k nearest neighbors
    const { distances, indices } = this.kdtree.query([lon, lat], this.k);

    if (indices.length === 0) {
      throw new Error('No locations found');
    }

    // Get predictions from each neighbor
    const predictions = [];
    for (const idx of indices) {
      const locId = this.locationIds[idx];
      const spline = this.locations.get(locId);
      if (spline) {
        predictions.push(spline.predict(hour, this.solarNoon));
      }
    }

    if (predictions.length === 0) {
      throw new Error('No valid predictions from neighbors');
    }

    // IDW weights
    const weights = this._idwWeights(distances.slice(0, predictions.length));

    // Weighted average
    let weightedSum = 0;
    for (let i = 0; i < predictions.length; i++) {
      weightedSum += weights[i] * predictions[i];
    }
    const prediction = weightedSum;

    // Weighted standard deviation as uncertainty
    let weightedVar = 0;
    for (let i = 0; i < predictions.length; i++) {
      weightedVar += weights[i] * Math.pow(predictions[i] - prediction, 2);
    }
    const uncertainty = Math.sqrt(weightedVar);

    return { distance: prediction, uncertainty };
  }

  _idwWeights(distances) {
    // Avoid division by zero
    const eps = 1e-10;
    const safeDistances = distances.map(d => Math.max(d, eps));
    const weights = safeDistances.map(d => 1 / Math.pow(d, this.power));
    const sum = weights.reduce((a, b) => a + b, 0);
    return weights.map(w => w / sum);
  }

  // Batch prediction
  predictBatch(points) {
    // points: [{lon, lat, hour}, ...]
    return points.map(p => this.predict(p.lon, p.lat, p.hour));
  }

  // Get metadata
  getVariant() {
    return this.metadata.variant;
  }

  getLocationCount() {
    return this.locationIds.length;
  }

  getBounds() {
    const lons = this.centroids.map(c => c[0]);
    const lats = this.centroids.map(c => c[1]);
    return {
      lonMin: Math.min(...lons),
      lonMax: Math.max(...lons),
      latMin: Math.min(...lats),
      latMax: Math.max(...lats)
    };
  }
}

// ============================================================================
// UMD / CommonJS / ES Module compatibility
// ============================================================================

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { SunDistanceInterpolator, KDTree, LocationSpline, hourToSolarElevation };
}

export { KDTree, LocationSpline, hourToSolarElevation };