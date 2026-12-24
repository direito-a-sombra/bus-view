const STOPS_URL = "https://direito-a-sombra.github.io/bus-view-data/stops.tgh.json";
const BOXES_URL = "https://direito-a-sombra.github.io/bus-view-data/objs/stops2boxes.json";
const IMGS_URL = "https://direito-a-sombra.github.io/bus-view-images";

const MARKER_STYLE = { radius: 3, fillColor: "#000", fillOpacity: 1, color: "#000", weight: 8, opacity: 0 };
const MARKER_STYLE_SELECTED = { ...MARKER_STYLE, radius: 6, weight: 1 };
const MARKER_STYLE_HIDE = { ...MARKER_STYLE, fillOpacity: 0, radius: 1, weight: 0 };

const stops = [];
const labels = [];
const id2boxes = {};
const id2marker = {};
const id2objs = {};

let selectedStop = null;
let selectedObjects = new Set();
let ignoreMapClick = false;

function fetchJson(url) {
  return fetch(url).then(res => res.json());
}

function centerCoord(stops) {
  let maxLat = stops[0].lat;
  let minLat = stops[0].lat;
  let maxLon = stops[0].lon;
  let minLon = stops[0].lon;

  stops.forEach(s => {
    maxLat = Math.max(maxLat, s.lat);
    minLat = Math.min(minLat, s.lat);
    maxLon = Math.max(maxLon, s.lon);
    minLon = Math.min(minLon, s.lon);
  });

  return [(maxLat + minLat) / 2, (maxLon + minLon) / 2];
}

function populateTextInfo(stop) {
  const textEl = document.querySelector("#image-info-text");

  const stop_info_str = `${stop.id}:<br>${stop.address} - ${stop.neighborhood} `;
  const searchTerms = [
    `${stop.address}, fortaleza, brazil`,
    `${stop.lat},${stop.lon}`,
  ];

  textEl.innerHTML = stop_info_str;

  const mEl = document.createElement("a");
  mEl.setAttribute("href", `https://www.google.com/maps/search/${searchTerms[0]}/`);
  mEl.setAttribute("target", "_blank");
  mEl.innerHTML = "map";
  textEl.appendChild(mEl);
}

function drawBoxes(stop) {
  const boxesEl = document.querySelector("#image-boxes");
  boxesEl.innerHTML = "";

  const objs = id2boxes[stop.id];
  objs.forEach(o => {
    if (selectedObjects.size == 0 || !selectedObjects.has(o.label)) return;

    const box = o.box;
    const bEl = document.createElement("div");
    bEl.classList.add("box", o.label);
    boxesEl.appendChild(bEl);

    bEl.style.left = `${box[0] * 100}%`;
    bEl.style.top = `${box[1] * 100}%`;

    bEl.style.width = `${(box[2] - box[0]) * 100}%`;
    bEl.style.height = `${(box[3] - box[1]) * 100}%`;
  });
}

function populateImage(stop) {
  const imgEl = document.querySelector("#image");
  imgEl.src = `${IMGS_URL}/${stop.image}`;
  drawBoxes(stop);
}

function handleMarkerClick(evt) {
  ignoreMapClick = true;
  clearSelectedStop();
  selectedStop = evt.target.stop.id;
  if (selectedStop) id2marker[selectedStop].setStyle(MARKER_STYLE_SELECTED);

  setTimeout(() => {
    populateImage(evt.target.stop);
    populateTextInfo(evt.target.stop);
  }, 20);

  setTimeout(() => {
    document.getElementById("image-info-wrapper").classList.add("show");
  }, 30);
}

function clearSelectedStop() {
  if (selectedStop) id2marker[selectedStop].setStyle(MARKER_STYLE);
  selectedStop = null;

  document.getElementById("image-info-wrapper").classList.remove("show");

  setTimeout(() => {
    document.querySelector("#image-boxes").innerHTML = "";
    document.querySelector("#image-info-text").innerHTML = "";
  }, 10);
}

function createMarkers(map, stops) {
  stops.forEach(stop => {
    const marker = L.circleMarker([stop.lat, stop.lon], MARKER_STYLE);
    marker.stop = stop;
    marker.on("click", handleMarkerClick);
    marker.addTo(map);
    id2marker[stop.id] = marker;
  });
}

function stopMatches(stopId) {
  return selectedObjects.difference(id2objs[stopId]).size == 0;
}

function styleFor(stopId) {
  if (stopId == selectedStop) return MARKER_STYLE_SELECTED;
  if (selectedObjects.size > 0 && !stopMatches(stopId)) return MARKER_STYLE_HIDE;
  return MARKER_STYLE;
}

function updateMarkers() {
  stops.forEach(stop => {
    id2marker[stop.id].setStyle(styleFor(stop.id));
  });
}

function handleMenuToggle(evt) {
  if (!evt.target.dataset.id) return;

  if (evt.target.checked) {
    selectedObjects.add(evt.target.dataset.id);
  } else {
    selectedObjects.delete(evt.target.dataset.id);
  }

  if (selectedStop) {
    clearSelectedStop();
    selectedStop = null;
  };

  updateMarkers();
}

function createButton(labelText, id) {
  const buttEl = document.createElement("label");
  buttEl.classList.add("toggle-button", id);

  const checkEl = document.createElement("input");
  checkEl.setAttribute("type", "checkbox");
  checkEl.classList.add("toggle-input");
  checkEl.dataset.id = id;

  const labelEl = document.createElement("span");
  labelEl.classList.add("toggle-label");
  labelEl.innerHTML = labelText;

  buttEl.appendChild(checkEl);
  buttEl.appendChild(labelEl);
  return buttEl;
}

function createMenu(labels) {
  const menuEl = document.getElementById("menu");
  labels.forEach(label => {
    const buttEl = createButton(label.replace("_", " "), label);
    buttEl.addEventListener("click", handleMenuToggle);
    menuEl.appendChild(buttEl);
  });
}

document.addEventListener("DOMContentLoaded", () => {
  Promise.all([
    fetchJson(STOPS_URL),
    fetchJson(BOXES_URL),
  ]).then(data => {
    Object.assign(stops, data[0].toSorted((a, b) => a.id - b.id));
    Object.assign(id2boxes, data[1]);
    Object.assign(labels, [...stops.reduce((a, c) => new Set([...a, ...c.objects]), new Set())]);

    stops.forEach(stop => {
      id2objs[stop.id] = new Set(stop.objects);
    });

    const mapCenter = centerCoord(stops);
    const map = L.map("map").setView(mapCenter, 12);
    const tileLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution:
        '&copy; <a href="http://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(map);

    map.on("click", () => {
      if (!ignoreMapClick && selectedStop !== null) {
        clearSelectedStop();
      }

      if (ignoreMapClick) {
        ignoreMapClick = false;
      }
    });

    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape" && selectedStop !== null) {
        clearSelectedStop();
      }
    });

    map.on("dragstart", () => {
      ignoreMapClick = true;
    });
    map.on("dragend", () => {
      ignoreMapClick = false;
    });

    createMenu(labels);
    createMarkers(map, stops);
  });
});
