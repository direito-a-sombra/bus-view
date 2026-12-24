const GEOJSON_URL = "https://direito-a-sombra.github.io/bus-view-satellites/data/sat_hex_sun_pred.geojson";

function fetchJson(url) {
  return fetch(url).then((res) => res.json());
}

function centerCoord(features) {
  const sums = [0, 0, 0];

  for (const p of features) {
    for (const [lon, lat] of p.geometry.coordinates[0]) {
      sums[0] += lat;
      sums[1] += lon;
      sums[2] += 1;
    }
  }

  return [sums[0] / sums[2], sums[1] / sums[2]];
}

// interpolateOranges(t)
// interpolateYlOrBr(t)
// interpolateYlOrBr(t)
function styleFilter(features, prop) {
  const colorInterpolator = d3.interpolateYlOrBr;
  const colorScaler = prop.scaler()
    .domain(d3.extent(features, d => d.properties[prop.name]))
    .interpolator(colorInterpolator)
    .clamp(true)
    .unknown("#dfdfdf");

  return (feature) => {
    return {
      fillColor: colorScaler(parseFloat(feature.properties[prop.name])),
      fillOpacity: 0.7,
      opacity: 0,
    };
  }
}

// Horner's method
// Ax^4 + Bx^3 + Cx^2 + Dx + E
//   = ((((0x + A)x + B)x + C)x + D)x + E
function applyPolynomial(x, coefs) {
  return coefs.reduceRight((sum, coef) => sum * x + coef, 0);
}

function styleInterpolation(time, prop) {
  const colorInterpolator = d3.interpolateYlOrBr;
  // const colorInterpolator = d3.interpolateLab("#edff00", "#222222");

  const colorScaler = prop.scaler()
    .domain([0.0, 1.0])
    .interpolator(colorInterpolator)
    .clamp(true)
    .unknown("#dfdfdf");

  return (feature) => {
    let shadePct = null;

    const distTotal = feature.properties["distancia_m"];
    if (distTotal !== null) {
      const coefs = feature.properties[prop.name];
      const distSol = applyPolynomial(time, coefs);
      shadePct = (distTotal - distSol) / distTotal;
    }

    return {
      fillColor: colorScaler(shadePct),
      fillOpacity: 0.7,
      opacity: 0,
    };
  }
}

let geoJsonLayer;

const scalers = {
  linear: d3.scaleSequential,
  sqrt: d3.scaleSequentialSqrt,
  log: d3.scaleSequentialLog,
};

const filterProps = [
  { name: "populacao_total", label: "population (count)", scaler: scalers.sqrt },
  { name: "SM_LOG", label: "income (minimum wage) (R$)", scaler: scalers.linear },
  // { name: "renda_media", label: "average income (R$)", scaler: scalers.sqrt },
  { name: "vegetation_pct", label: "vegetation (%)", scaler: scalers.sqrt },
  { name: "numero_paradas", label: "bus stops (count)", scaler: scalers.linear },
  // { name: "distancia_m", label: "15-minute paths to bus stop (m)", scaler: scalers.linear },
];

const interProps = [
  { name: "predios_arvores_coefs_dist_sol_m", label: "15-minute shade paths:<br>buildings+trees (%)", scaler: scalers.linear },
  { name: "predios_coefs_dist_sol_m", label: "15-minute shade paths:<br>buildings only (%)", scaler: scalers.linear },
]
let selInter = interProps[0];

let selButton = null;

document.addEventListener("DOMContentLoaded", async () => {
  const geoData = await fetchJson(GEOJSON_URL);
  const mapCenter = centerCoord(geoData.features);

  const map = L.map("map").setView(mapCenter, 12);

  const tileLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution:
      '&copy; <a href="http://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);

  filterProps.forEach(p => {
    const buttEl = document.createElement("button");
    buttEl.classList.add("menu-button");
    buttEl.innerHTML = p.label;

    buttEl.addEventListener("click", () => {
      geoJsonLayer?.remove();
      geoJsonLayer = L.geoJSON(geoData.features, { style: styleFilter(geoData.features, p) });
      geoJsonLayer.addTo(map);
      document.querySelector("#menu-sliders").classList.add("disabled");

      selButton?.classList.remove("selected");
      buttEl.classList.add("selected");
      selButton = buttEl;
    });
    document.querySelector("#menu-buttons").appendChild(buttEl);
  });

  const timeSliderEl = document.querySelector("#time-slider");
  const getTimeFloat = () => {
    const factor = Math.round(parseFloat(timeSliderEl.getAttribute("min")) / 7);
    return parseInt(timeSliderEl.value) / factor;
  }

  interProps.forEach(p => {
    const buttEl = document.createElement("button");
    buttEl.classList.add("menu-button");
    buttEl.innerHTML = p.label;

    buttEl.addEventListener("click", () => {
      const timeFloat = getTimeFloat();

      geoJsonLayer?.remove();
      geoJsonLayer = L.geoJSON(geoData.features, { style: styleInterpolation(timeFloat, p) });
      geoJsonLayer.addTo(map);

      document.querySelector("#menu-sliders").classList.remove("disabled");
      selInter = p;

      selButton?.classList.remove("selected");
      buttEl.classList.add("selected");
      selButton = buttEl;
    });
    document.querySelector("#menu-buttons").appendChild(buttEl);
  });

  timeSliderEl.addEventListener("input", () => {
    const timeFloat = getTimeFloat();

    const hours = parseInt(timeFloat);
    const minutes = Math.round((parseFloat(timeFloat) - hours) * 60);

    const hoursStr = String(hours).padStart(2, "0");
    const minutesStr = String(minutes).padStart(2, "0");

    document.querySelector("#time-display").value = `${hoursStr}:${minutesStr}`;

    geoJsonLayer?.remove();
    geoJsonLayer = L.geoJSON(geoData.features, { style: styleInterpolation(timeFloat, selInter) });
    geoJsonLayer.addTo(map);
  });

  document.querySelector("#menu-buttons").querySelector("button").click();
});
