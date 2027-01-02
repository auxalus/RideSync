const accessToken = document
  .querySelector('meta[name="mapbox-public-token"]')
  ?.getAttribute("content")
  ?.trim();
const locationInputs = Array.from(
  document.querySelectorAll("[data-mapbox-location-role]"),
);
const geolocateButtons = Array.from(
  document.querySelectorAll("[data-geolocate-target], [data-geolocate-map]"),
);
const mapElements = Array.from(
  document.querySelectorAll("#ride-map, #explore-map"),
);
const hostDistancePills = Array.from(
  document.querySelectorAll("[data-rider-distance-pill]"),
);
const mapStates = new Map();
const selectedCoordinates = new WeakMap();
const userEditedInputs = new WeakSet();
const emptyRoute = { type: "FeatureCollection", features: [] };

let lastDevicePosition = null;
let cachedReverseLocation = null;
let pendingDeviceLocation = null;
let geolocationRequestPromise = null;

function setMapStatus(message) {
  document
    .querySelectorAll("#ride-route-status, #explore-route-status")
    .forEach((element) => {
      element.textContent = message;
    });
}

function haversineMeters(lat1, lng1, lat2, lng2) {
  const earthRadiusM = 6371000;
  const toRad = (deg) => (deg * Math.PI) / 180;
  const phi1 = toRad(lat1);
  const phi2 = toRad(lat2);
  const dPhi = toRad(lat2 - lat1);
  const dLambda = toRad(lng2 - lng1);
  const a =
    Math.sin(dPhi / 2) ** 2 +
    Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
  return Math.round(
    earthRadiusM * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)),
  );
}

function formatDistanceAway(meters) {
  if (!Number.isFinite(meters)) return "Distance unavailable";
  if (meters < 1000) return `${Math.round(meters)} m away`;
  return `${(meters / 1000).toFixed(1)} km away`;
}

function updateHostDistancePills() {
  if (!lastDevicePosition || !hostDistancePills.length) return;
  hostDistancePills.forEach((pill) => {
    const rawLat = pill.dataset.riderLat || pill.dataset.pickupLat;
    const rawLng = pill.dataset.riderLng || pill.dataset.pickupLng;
    const lat = Number.parseFloat(rawLat);
    const lng = Number.parseFloat(rawLng);
    if (Number.isFinite(lat) && Number.isFinite(lng)) {
      const meters = haversineMeters(
        lastDevicePosition.lat,
        lastDevicePosition.lng,
        lat,
        lng,
      );
      pill.textContent = formatDistanceAway(meters);
    }
  });
}

function formatCoordinateBadge(lat, lng) {
  const latDir = lat >= 0 ? "N" : "S";
  const lngDir = lng >= 0 ? "E" : "W";
  return `${Math.abs(lat).toFixed(4)}° ${latDir} · ${Math.abs(lng).toFixed(4)}° ${lngDir}`;
}

function updateCoordinateBadges(lat, lng) {
  const formatted = formatCoordinateBadge(lat, lng);
  document
    .querySelectorAll("#ride-map-coords, #explore-map-coords")
    .forEach((element) => {
      element.textContent = formatted;
    });
  document.getElementById("svg-user-location-pin")?.removeAttribute("hidden");
}

function createAccuracyPolygon(lng, lat, accuracyMeters) {
  if (!Number.isFinite(accuracyMeters) || accuracyMeters <= 0) {
    return emptyRoute;
  }
  const radius = Math.min(accuracyMeters, 2500);
  const steps = 32;
  const latOffset = radius / 111320;
  const cosLat = Math.max(Math.abs(Math.cos((lat * Math.PI) / 180)), 0.01);
  const lngOffset = radius / (111320 * cosLat);
  const ring = [];
  for (let i = 0; i <= steps; i += 1) {
    const angle = (i / steps) * Math.PI * 2;
    ring.push([
      lng + lngOffset * Math.cos(angle),
      lat + latOffset * Math.sin(angle),
    ]);
  }
  return {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: {},
        geometry: {
          type: "Polygon",
          coordinates: [ring],
        },
      },
    ],
  };
}

function formatReverseGeocodeLabel(payload, lat, lng) {
  const fallback = `Current location (${lat.toFixed(4)}, ${lng.toFixed(4)})`;
  const props = payload?.features?.[0]?.properties;
  if (!props) return fallback;

  const primary = (
    props.name_preferred ||
    props.name ||
    props.address ||
    ""
  ).trim();
  const area = (
    props.context?.locality?.name ||
    props.context?.neighborhood?.name ||
    props.context?.place?.name ||
    ""
  ).trim();

  let label = primary;
  if (primary && area && !primary.toLowerCase().includes(area.toLowerCase())) {
    label = `${primary}, ${area}`;
  } else if (!label) {
    label = props.full_address || props.place_formatted || fallback;
  }
  return label.slice(0, 150);
}

async function reverseGeocodeCoordinates(lng, lat) {
  if (
    cachedReverseLocation &&
    Math.abs(cachedReverseLocation.lat - lat) < 0.00025 &&
    Math.abs(cachedReverseLocation.lng - lng) < 0.00025
  ) {
    return cachedReverseLocation.label;
  }

  const fallback = `Current location (${lat.toFixed(4)}, ${lng.toFixed(4)})`;
  if (!accessToken) {
    return fallback;
  }

  try {
    const url = new URL("https://api.mapbox.com/search/searchbox/v1/reverse");
    url.searchParams.set("longitude", String(lng));
    url.searchParams.set("latitude", String(lat));
    url.searchParams.set("language", "en");
    url.searchParams.set("limit", "1");
    url.searchParams.set("access_token", accessToken);
    const payload = await fetchJson(url);
    const label = formatReverseGeocodeLabel(payload, lat, lng);
    cachedReverseLocation = { lat, lng, label };
    return label;
  } catch (error) {
    console.warn("Reverse geocoding unavailable, using coordinates.", error);
    return fallback;
  }
}

function createSvgNode(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(attrs).forEach(([key, value]) => {
    node.setAttribute(key, value);
  });
  return node;
}

function createStandingUserMarkerElement() {
  const wrapper = document.createElement("div");
  wrapper.className = "ridesync-user-marker";
  wrapper.setAttribute("role", "img");
  wrapper.setAttribute("aria-label", "Your current device location");
  wrapper.title = "You are here";

  const inner = document.createElement("div");
  inner.className = "ridesync-user-marker-inner";

  const svg = createSvgNode("svg", {
    viewBox: "0 0 42 50",
    width: "42",
    height: "50",
    "aria-hidden": "true",
    style:
      "overflow:visible; filter:drop-shadow(0 3px 5px rgb(7 20 50 / 0.35));",
  });

  // Ground stance shadow + spot dot directly beneath the feet
  svg.append(
    createSvgNode("ellipse", {
      cx: "21",
      cy: "44.5",
      rx: "9.5",
      ry: "3.5",
      fill: "#1A73E8",
      opacity: "0.35",
    }),
    createSvgNode("circle", {
      cx: "21",
      cy: "44.5",
      r: "3.2",
      fill: "#1A73E8",
      stroke: "#FFFFFF",
      "stroke-width": "1.6",
    }),
    // Standing person legs
    createSvgNode("path", {
      d: "M16.2 29.5 H20.2 V42.4 C20.2 43.6 19.3 44.3 18.2 44.3 C17.1 44.3 16.2 43.6 16.2 42.4 Z M21.8 29.5 H25.8 V42.4 C25.8 43.6 24.9 44.3 23.8 44.3 C22.7 44.3 21.8 43.6 21.8 42.4 Z",
      fill: "#1D2948",
      stroke: "#FFFFFF",
      "stroke-width": "3",
      "stroke-linejoin": "round",
      style: "paint-order: stroke;",
    }),
    // Torso & arms
    createSvgNode("path", {
      d: "M12.4 26.8 V18.8 C12.4 15.9 15.1 14.3 21 14.3 C26.9 14.3 29.6 15.9 29.6 18.8 V26.8 C29.6 28.2 27.1 28.2 27.1 26.8 V19.8 H26 V30 H16 V19.8 H14.9 V26.8 C14.9 28.2 12.4 28.2 12.4 26.8 Z",
      fill: "#1A73E8",
      stroke: "#FFFFFF",
      "stroke-width": "3",
      "stroke-linejoin": "round",
      style: "paint-order: stroke;",
    }),
    // Head
    createSvgNode("circle", {
      cx: "21",
      cy: "8.8",
      r: "4.6",
      fill: "#1D2948",
      stroke: "#FFFFFF",
      "stroke-width": "2.6",
    }),
  );

  inner.append(svg);
  wrapper.append(inner);
  return wrapper;
}

async function renderLocationOnMapState(state, position, centerMap) {
  const { lng, lat, accuracy } = position;
  state.userCoords = [lng, lat];
  const ready = await state.ready;
  if (!ready || !window.mapboxgl) return;

  if (!state.userMarker) {
    state.userMarker = new window.mapboxgl.Marker({
      element: createStandingUserMarkerElement(),
      anchor: "bottom",
      offset: [0, 5],
    })
      .setLngLat([lng, lat])
      .addTo(state.map);
  } else {
    state.userMarker.setLngLat([lng, lat]);
  }

  state.map
    .getSource("ridesync-user-accuracy")
    ?.setData(createAccuracyPolygon(lng, lat, accuracy));

  if (centerMap && !state.hasActiveRoute) {
    state.map.easeTo({
      center: [lng, lat],
      zoom: Math.max(state.map.getZoom(), 14),
      duration: 600,
    });
  }
}

function showLocationAcrossMaps(
  position,
  { mapId = "", centerMap = true } = {},
) {
  pendingDeviceLocation = { ...position, centerMap };
  updateCoordinateBadges(position.lat, position.lng);
  mapStates.forEach((state, id) => {
    const shouldCenter = centerMap && (!mapId || mapId === id);
    renderLocationOnMapState(state, position, shouldCenter);
  });
}

function applyLocationToInput(input, coords, label) {
  if (!input) return;
  input.value = label;
  userEditedInputs.delete(input);
  input.dataset.geolocated = "true";
  selectedCoordinates.set(input, coords);
  input.dispatchEvent(
    new Event("ridesync:location-selected", { bubbles: true }),
  );
}

function formatGeolocationError(error) {
  if (!error) return "Unable to fetch device location.";
  if (error.code === error.PERMISSION_DENIED) {
    return "Location permission was denied. Allow browser location access or enter pickup manually.";
  }
  if (error.code === error.POSITION_UNAVAILABLE) {
    return "Device location is unavailable right now. Enter pickup manually or try again.";
  }
  if (error.code === error.TIMEOUT) {
    return "Timed out waiting for device location. Tap locate to try again.";
  }
  return "Unable to fetch device location.";
}

function getCurrentBrowserPosition(manual) {
  if (geolocationRequestPromise) return geolocationRequestPromise;
  geolocationRequestPromise = new Promise((resolve, reject) => {
    navigator.geolocation.getCurrentPosition(resolve, reject, {
      enableHighAccuracy: true,
      timeout: 12000,
      maximumAge: manual ? 0 : 10000,
    });
  }).finally(() => {
    geolocationRequestPromise = null;
  });
  return geolocationRequestPromise;
}

function setLocateButtonsBusy(isBusy) {
  geolocateButtons.forEach((button) => {
    button.disabled = isBusy;
    if (isBusy) {
      button.setAttribute("aria-busy", "true");
    } else {
      button.removeAttribute("aria-busy");
    }
  });
}

async function applyResolvedDevicePosition(
  coordsPayload,
  { manual = false, targetInput = null, mapId = "" } = {},
) {
  const { longitude: lng, latitude: lat, accuracy } = coordsPayload;
  const position = { lng, lat, accuracy };
  lastDevicePosition = position;
  showLocationAcrossMaps(position, { mapId, centerMap: true });
  updateHostDistancePills();

  const label = await reverseGeocodeCoordinates(lng, lat);
  const coords = [lng, lat];

  if (targetInput) {
    applyLocationToInput(targetInput, coords, label);
  }
  locationInputs.forEach((input) => {
    if (input === targetInput) return;
    if (
      input.dataset.autoGeolocate === "true" &&
      !userEditedInputs.has(input)
    ) {
      applyLocationToInput(input, coords, label);
    }
  });

  if (manual || targetInput) {
    setMapStatus(`Using your device location: ${label}`);
  }
  return label;
}

async function locateDevice({
  manual = false,
  targetInput = null,
  mapId = "",
} = {}) {
  if (!("geolocation" in navigator)) {
    const message = "Device location is not supported in this browser.";
    if (manual) {
      setMapStatus(message);
      window.RideSync?.showToast?.(message, "error");
    }
    return;
  }

  if (manual) {
    setLocateButtonsBusy(true);
    setMapStatus("Fetching current device location…");
  }

  try {
    const pos = await getCurrentBrowserPosition(manual);
    await applyResolvedDevicePosition(pos.coords, {
      manual,
      targetInput,
      mapId,
    });
  } catch (error) {
    const message = formatGeolocationError(error);
    if (manual) {
      setMapStatus(message);
      window.RideSync?.showToast?.(message, "error");
    } else if (error?.code === error?.PERMISSION_DENIED) {
      setMapStatus(
        "Location access not granted · tap Use my location to detect pickup from your device.",
      );
    }
  } finally {
    if (manual) {
      setLocateButtonsBusy(false);
    }
  }
}

async function runAutoGeolocation() {
  if (!("geolocation" in navigator)) return;
  const shouldAutoLocate = locationInputs.some(
    (input) => input.dataset.autoGeolocate === "true",
  );
  if (!shouldAutoLocate && !mapElements.length && !hostDistancePills.length) {
    return;
  }

  if (navigator.permissions?.query) {
    try {
      const status = await navigator.permissions.query({ name: "geolocation" });
      if (status.state === "denied") {
        setMapStatus(
          "Location access blocked · click Use my location or enter pickup manually.",
        );
        return;
      }
    } catch {
      // Ignore browsers where Permissions API does not support geolocation query
    }
  }
  locateDevice({ manual: false });
}

function createSessionToken() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10).join("")}`;
}

function createSearchUrl(endpoint, params) {
  const url = new URL(`https://api.mapbox.com/search/searchbox/v1/${endpoint}`);
  Object.entries(params).forEach(([name, value]) => {
    url.searchParams.set(name, value);
  });
  url.searchParams.set("access_token", accessToken);
  return url;
}

async function fetchJson(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    throw new Error(`Mapbox request failed with HTTP ${response.status}.`);
  }
  const payload = await response.json();
  if (payload.message || payload.code === "NotAuthorized") {
    throw new Error(payload.message || "Mapbox rejected the public token.");
  }
  return payload;
}

function hideSuggestions(input, state) {
  state.list.hidden = true;
  input.setAttribute("aria-expanded", "false");
  state.activeIndex = -1;
}

function showMessage(input, state, message) {
  state.list.replaceChildren();
  const item = document.createElement("li");
  item.className = "mapbox-suggestion-message";
  item.setAttribute("role", "status");
  item.textContent = message;
  state.list.append(item);
  state.list.hidden = false;
  input.setAttribute("aria-expanded", "true");
}

function setActiveSuggestion(input, state, index) {
  const options = Array.from(state.list.querySelectorAll('[role="option"]'));
  if (!options.length) return;
  state.activeIndex = (index + options.length) % options.length;
  options.forEach((option, optionIndex) => {
    option.setAttribute(
      "aria-selected",
      optionIndex === state.activeIndex ? "true" : "false",
    );
  });
  options[state.activeIndex].focus();
}

function renderSuggestions(input, state, suggestions) {
  state.list.replaceChildren();
  suggestions.forEach((suggestion) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const name = document.createElement("span");
    const address = document.createElement("span");

    item.setAttribute("role", "presentation");
    button.type = "button";
    button.className = "mapbox-suggestion-option";
    button.setAttribute("role", "option");
    button.setAttribute("aria-selected", "false");
    name.className = "mapbox-suggestion-name";
    name.textContent = suggestion.name_preferred || suggestion.name;
    address.className = "mapbox-suggestion-address";
    address.textContent =
      suggestion.full_address || suggestion.place_formatted || "";
    button.append(name, address);
    button.addEventListener("mousedown", (event) => event.preventDefault());
    button.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setActiveSuggestion(input, state, state.activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActiveSuggestion(input, state, state.activeIndex - 1);
      } else if (event.key === "Escape") {
        event.preventDefault();
        hideSuggestions(input, state);
        input.focus();
      }
    });
    button.addEventListener("click", () =>
      selectSuggestion(input, state, suggestion),
    );
    item.append(button);
    state.list.append(item);
  });

  const attribution = document.createElement("li");
  attribution.className = "mapbox-search-attribution";
  attribution.textContent = "Search powered by Mapbox";
  state.list.append(attribution);
  state.activeIndex = -1;
  state.list.hidden = suggestions.length === 0;
  input.setAttribute("aria-expanded", suggestions.length ? "true" : "false");
}

async function selectSuggestion(input, state, suggestion) {
  state.controller?.abort();
  const requestId = ++state.requestId;
  const sessionToken = state.sessionToken;
  if (!sessionToken) return;
  state.controller = new AbortController();
  showMessage(input, state, "Loading location…");

  try {
    const url = createSearchUrl(
      `retrieve/${encodeURIComponent(suggestion.mapbox_id)}`,
      {
        session_token: sessionToken,
        language: "en",
      },
    );
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    const feature = payload.features?.[0];
    const coordinates = feature?.geometry?.coordinates;
    if (
      !Array.isArray(coordinates) ||
      coordinates.length < 2 ||
      !coordinates.slice(0, 2).every(Number.isFinite)
    ) {
      throw new Error(
        "Mapbox did not return usable coordinates for this place.",
      );
    }

    const label = (
      feature.properties?.name_preferred ||
      feature.properties?.name ||
      suggestion.name_preferred ||
      suggestion.name ||
      input.value
    ).trim();
    if (label) {
      input.value = label;
    }
    delete input.dataset.geolocated;
    selectedCoordinates.set(input, coordinates.slice(0, 2));
    state.sessionToken = null;
    hideSuggestions(input, state);
    input.dispatchEvent(
      new Event("ridesync:location-selected", { bubbles: true }),
    );
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    console.error("Mapbox location lookup failed.", error);
    showMessage(
      input,
      state,
      "Location lookup failed. Check the Mapbox token and Search Box access.",
    );
  }
}

async function loadSuggestions(input, state, query, requestId) {
  state.controller?.abort();
  state.controller = new AbortController();
  try {
    const proximity = lastDevicePosition
      ? `${lastDevicePosition.lng},${lastDevicePosition.lat}`
      : "73.8567,18.5204";
    const url = createSearchUrl("suggest", {
      q: query.slice(0, 256),
      language: "en",
      limit: "5",
      country: "IN",
      proximity,
      session_token: state.sessionToken,
    });
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    renderSuggestions(input, state, payload.suggestions || []);
    if (!payload.suggestions?.length) {
      showMessage(input, state, "No matching places found.");
    }
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    console.error("Mapbox place suggestions failed.", error);
    showMessage(
      input,
      state,
      "Place search failed. Check the Mapbox token and Search Box access.",
    );
  }
}

function initializeLocationInput(input) {
  const list = document.createElement("ul");
  list.id = `${input.id}-mapbox-suggestions`;
  list.className = "mapbox-suggestions";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  input.parentElement.classList.add("mapbox-autocomplete-container");
  input.parentElement.append(list);
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");

  const state = { list, requestId: 0, activeIndex: -1, sessionToken: null };

  input.addEventListener("input", () => {
    selectedCoordinates.delete(input);
    state.controller?.abort();
    window.clearTimeout(state.timer);
    const query = input.value.trim();
    const requestId = ++state.requestId;
    if (query.length < 3) {
      state.sessionToken = null;
      hideSuggestions(input, state);
      input.dispatchEvent(
        new Event("ridesync:location-changed", { bubbles: true }),
      );
      return;
    }
    state.sessionToken ||= createSessionToken();
    state.timer = window.setTimeout(
      () => loadSuggestions(input, state, query, requestId),
      250,
    );
    input.dispatchEvent(
      new Event("ridesync:location-changed", { bubbles: true }),
    );
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" && !state.list.hidden) {
      event.preventDefault();
      setActiveSuggestion(input, state, 0);
    } else if (event.key === "Escape") {
      hideSuggestions(input, state);
    } else if (event.key === "Enter" && !state.list.hidden) {
      const active = state.list.querySelector('[aria-selected="true"]');
      if (active) {
        event.preventDefault();
        active.click();
      }
    }
  });
  input.addEventListener("blur", () => {
    window.setTimeout(() => hideSuggestions(input, state), 120);
  });
}

function clearRoute(state) {
  state.hasActiveRoute = false;
  state.map.getSource("ridesync-route")?.setData(emptyRoute);
}

function estimateRapidoFare(distanceMeters) {
  if (!Number.isFinite(distanceMeters)) return null;
  const km = Math.max(0, distanceMeters / 1000);
  const extraKm = Math.max(0, km - 1.5);
  const bikeFare = Math.max(20, Math.min(500, Math.round(20 + extraKm * 7)));
  const cabFare = Math.max(60, Math.round(40 + km * 14));
  return { km: km.toFixed(1), bikeFare, cabFare };
}

function formatRouteSummary(route) {
  const distance = Number.isFinite(route.distance)
    ? `${(route.distance / 1000).toFixed(1)} km`
    : "distance unavailable";
  const duration = Number.isFinite(route.duration)
    ? `${Math.max(1, Math.round(route.duration / 60))} min`
    : "ETA unavailable";
  const est = estimateRapidoFare(route.distance);
  const fareText = est
    ? ` · Est. ₹${est.bikeFare} (vs ₹${est.cabFare} cab)`
    : "";
  return `Driving-profile estimate · ${distance} · ${duration}${fareText}`;
}

async function previewRoute(form) {
  const state = mapStates.get(form.dataset.routePreviewMap);
  const originInput = form.querySelector(
    '[data-mapbox-location-role="origin"]',
  );
  const destinationInput = form.querySelector(
    '[data-mapbox-location-role="destination"]',
  );
  if (!state || !originInput || !destinationInput) return;

  const origin = selectedCoordinates.get(originInput);
  const destination = selectedCoordinates.get(destinationInput);
  if (!origin || !destination) {
    state.requestId += 1;
    state.lastRouteKey = "";
    state.controller?.abort();
    clearRoute(state);
    if (origin && originInput.dataset.geolocated === "true") {
      state.status.textContent = `Current location set (${originInput.value}). Pick a destination from suggestions to preview route.`;
    } else {
      state.status.textContent =
        "Choose pickup and destination from the suggestions to preview a route.";
    }
    return;
  }

  const routeKey = `${origin.join(",")};${destination.join(",")}`;
  if (state.lastRouteKey === routeKey) return;
  const requestId = ++state.requestId;
  state.lastRouteKey = routeKey;
  state.controller?.abort();
  state.controller = new AbortController();
  clearRoute(state);
  state.status.textContent = "Calculating driving-profile route…";

  try {
    const coordinates = `${origin.join(",")};${destination.join(",")}`;
    const url = new URL(
      `https://api.mapbox.com/directions/v5/mapbox/driving/${coordinates}`,
    );
    url.searchParams.set("alternatives", "false");
    url.searchParams.set("geometries", "geojson");
    url.searchParams.set("overview", "full");
    url.searchParams.set("access_token", accessToken);
    const payload = await fetchJson(url, state.controller.signal);
    if (requestId !== state.requestId) return;
    const route = payload.routes?.[0];
    if (!route?.geometry?.coordinates?.length) {
      state.lastRouteKey = "";
      state.status.textContent =
        "Mapbox could not find a road route for those places.";
      return;
    }

    const mapReady = await state.ready;
    if (requestId !== state.requestId) return;
    if (!mapReady) {
      state.status.textContent =
        "Mapbox could not load the map. Check the public token and style access.";
      return;
    }
    state.hasActiveRoute = true;
    state.map.getSource("ridesync-route").setData({
      type: "Feature",
      properties: {},
      geometry: route.geometry,
    });
    const bounds = route.geometry.coordinates.reduce(
      (result, coordinate) => result.extend(coordinate),
      new window.mapboxgl.LngLatBounds(
        route.geometry.coordinates[0],
        route.geometry.coordinates[0],
      ),
    );
    state.map.fitBounds(bounds, { padding: 48, maxZoom: 14 });
    state.status.textContent = formatRouteSummary(route);
  } catch (error) {
    if (error.name === "AbortError" || requestId !== state.requestId) return;
    state.lastRouteKey = "";
    console.error("Mapbox route preview failed.", error);
    state.status.textContent =
      "Route preview failed. Check the Mapbox token and Directions access.";
  }
}

function scheduleRoutePreview(form) {
  window.clearTimeout(form.mapboxRouteTimer);
  form.mapboxRouteTimer = window.setTimeout(() => previewRoute(form), 180);
}

function initializeMapboxMap(element) {
  element.classList.remove("hidden");
  const initialCenter = lastDevicePosition
    ? [lastDevicePosition.lng, lastDevicePosition.lat]
    : [73.8567, 18.5204];
  const map = new window.mapboxgl.Map({
    container: element,
    style: "mapbox://styles/mapbox/streets-v12",
    center: initialCenter,
    zoom: lastDevicePosition ? 13.5 : 11,
  });
  map.addControl(
    new window.mapboxgl.NavigationControl({ showCompass: false }),
    "bottom-right",
  );

  const geolocateControl = new window.mapboxgl.GeolocateControl({
    positionOptions: { enableHighAccuracy: true, timeout: 10000 },
    trackUserLocation: false,
    showUserHeading: false,
    showAccuracyCircle: false,
  });
  map.addControl(geolocateControl, "bottom-right");

  let resolveReady;
  const state = {
    map,
    status: document.getElementById(
      element.id === "ride-map" ? "ride-route-status" : "explore-route-status",
    ),
    requestId: 0,
    lastRouteKey: "",
    loaded: false,
    hasActiveRoute: false,
    userCoords: null,
    userMarker: null,
    ready: new Promise((resolve) => {
      resolveReady = resolve;
    }),
  };

  geolocateControl.on("geolocate", (event) => {
    const defaultTarget =
      element.id === "ride-map"
        ? document.getElementById("ride-pickup-input")
        : document.getElementById("ex-pickup");
    applyResolvedDevicePosition(event.coords, {
      manual: true,
      targetInput: defaultTarget,
      mapId: element.id,
    });
  });

  geolocateControl.on("error", (error) => {
    setMapStatus(formatGeolocationError(error));
  });

  map.once("load", () => {
    map.addSource("ridesync-user-accuracy", {
      type: "geojson",
      data: emptyRoute,
    });
    map.addLayer({
      id: "ridesync-user-accuracy-fill",
      type: "fill",
      source: "ridesync-user-accuracy",
      paint: { "fill-color": "#1A73E8", "fill-opacity": 0.14 },
    });
    map.addLayer({
      id: "ridesync-user-accuracy-stroke",
      type: "line",
      source: "ridesync-user-accuracy",
      paint: {
        "line-color": "#1A73E8",
        "line-width": 1.5,
        "line-opacity": 0.45,
      },
    });
    map.addSource("ridesync-route", {
      type: "geojson",
      data: emptyRoute,
    });
    map.addLayer({
      id: "ridesync-route-line",
      type: "line",
      source: "ridesync-route",
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": "#1A73E8", "line-width": 5 },
    });
    state.loaded = true;
    resolveReady(true);

    if (pendingDeviceLocation) {
      renderLocationOnMapState(
        state,
        pendingDeviceLocation,
        pendingDeviceLocation.centerMap,
      );
    }
  });

  map.on("error", (event) => {
    console.error("Mapbox map error.", event.error || event);
    if (!state.loaded) {
      resolveReady(false);
      if (element.id === "ride-map") {
        element.classList.add("hidden");
        document.getElementById("pune-gmap-svg")?.removeAttribute("hidden");
        document
          .getElementById("legacy-map-controls")
          ?.classList.remove("hidden");
      }
    }
    if (state.status) {
      state.status.textContent =
        "Mapbox could not load the map. Check the public token and style access.";
    }
  });
  mapStates.set(element.id, state);

  if (element.id === "ride-map") {
    document.getElementById("pune-gmap-svg")?.setAttribute("hidden", "");
    document.getElementById("legacy-map-controls")?.classList.add("hidden");
  }
}

function initializeMapboxScript() {
  if (window.mapboxgl?.Map) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://api.mapbox.com/mapbox-gl-js/v3.37.0/mapbox-gl.js";
    script.async = true;
    script.referrerPolicy = "strict-origin-when-cross-origin";
    script.onload = resolve;
    script.onerror = () => reject(new Error("Mapbox GL JS failed to load."));
    document.head.append(script);
  });
}

function initializeGeolocationControls() {
  locationInputs.forEach((input) => {
    input.addEventListener("input", () => {
      userEditedInputs.add(input);
      delete input.dataset.geolocated;
    });
  });

  geolocateButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const targetId = button.dataset.geolocateTarget;
      const targetInput = targetId ? document.getElementById(targetId) : null;
      const mapId = button.dataset.geolocateMap || "";
      locateDevice({ manual: true, targetInput, mapId });
    });
  });
}

async function forwardGeocodeQuery(query) {
  if (!accessToken || !query) return null;
  try {
    const url = new URL("https://api.mapbox.com/search/searchbox/v1/forward");
    url.searchParams.set("q", query.slice(0, 200));
    url.searchParams.set("language", "en");
    url.searchParams.set("limit", "1");
    url.searchParams.set("country", "IN");
    url.searchParams.set("proximity", "73.8567,18.5204");
    url.searchParams.set("access_token", accessToken);
    const payload = await fetchJson(url);
    const coords = payload.features?.[0]?.geometry?.coordinates;
    if (
      Array.isArray(coords) &&
      coords.length >= 2 &&
      coords.slice(0, 2).every(Number.isFinite)
    ) {
      return coords.slice(0, 2);
    }
  } catch (error) {
    console.warn("Forward geocoding failed.", error);
  }
  return null;
}

function createHostMarkerElement() {
  const hostDot = document.createElement("div");
  hostDot.className = "ridesync-host-marker";
  hostDot.setAttribute("role", "img");
  hostDot.setAttribute("aria-label", "Your current host location");
  hostDot.title = "You (Host)";
  hostDot.textContent = "You";
  return hostDot;
}

function initRiderLocationSharing() {
  const shareBtn = document.getElementById("share-rider-location-btn");
  const statusEl = document.getElementById("rider-share-status");
  if (!shareBtn) return;

  const shareUrl = shareBtn.dataset.shareLocationUrl;
  let lastSentAt = 0;
  let lastSentCoords = null;
  let watchId = null;

  const sendRiderCoords = async (pos, manual) => {
    const lat = Number(pos.coords.latitude.toFixed(6));
    const lng = Number(pos.coords.longitude.toFixed(6));
    const now = Date.now();
    if (!manual && lastSentCoords) {
      const movedM = haversineMeters(
        lastSentCoords.lat,
        lastSentCoords.lng,
        lat,
        lng,
      );
      if (now - lastSentAt < 4000 && movedM < 10) return;
    }
    lastDevicePosition = {
      lat,
      lng,
      accuracy: pos.coords.accuracy,
    };
    try {
      const result = await window.RideSync.postJson(shareUrl, {
        rider_lat: String(lat),
        rider_lng: String(lng),
      });
      lastSentAt = Date.now();
      lastSentCoords = { lat, lng };
      if (statusEl) {
        const acc = Number.isFinite(pos.coords.accuracy)
          ? ` · ±${Math.round(pos.coords.accuracy)} m`
          : "";
        statusEl.textContent = `${result.message || "Live GPS broadcasting."} (${lat.toFixed(4)}, ${lng.toFixed(4)}${acc})`;
      }
      if (manual) {
        window.RideSync?.showToast?.("Live device location shared with host.");
      }
    } catch (error) {
      if (manual && statusEl) {
        statusEl.textContent = error.message || "Could not share location.";
      }
    }
  };

  const pushLocation = async (manual) => {
    if (!("geolocation" in navigator)) {
      if (manual && statusEl) {
        statusEl.textContent =
          "Device location is not supported in this browser.";
      }
      return;
    }
    if (manual) {
      shareBtn.disabled = true;
      if (statusEl) statusEl.textContent = "Fetching fresh device GPS…";
    }
    try {
      const pos = await getCurrentBrowserPosition(true);
      await sendRiderCoords(pos, manual);
      startWatching();
    } catch (error) {
      if (manual && statusEl) {
        statusEl.textContent = formatGeolocationError(error);
      }
    } finally {
      if (manual) shareBtn.disabled = false;
    }
  };

  const startWatching = () => {
    if (watchId !== null || !("geolocation" in navigator)) return;
    try {
      watchId = navigator.geolocation.watchPosition(
        (pos) => {
          sendRiderCoords(pos, false);
        },
        () => {
          // Keep current state quietly on transient GPS errors
        },
        {
          enableHighAccuracy: true,
          timeout: 15000,
          maximumAge: 0,
        },
      );
    } catch {
      watchId = null;
    }
  };

  shareBtn.addEventListener("click", () => pushLocation(true));
  if ("geolocation" in navigator) {
    // Automatically broadcast real-time GPS while active ride is open
    pushLocation(false);
    startWatching();
    window.setInterval(() => {
      if (document.visibilityState !== "hidden") {
        pushLocation(false);
      }
    }, 25000);
  }
}

function initRiderLocationModal() {
  const dialog = document.getElementById("rider-location-dialog");
  if (!dialog) return;

  const subtitleEl = document.getElementById("rl-rider-subtitle");
  const distValEl = document.getElementById("rl-distance-val");
  const distSubEl = document.getElementById("rl-distance-sub");
  const addrValEl = document.getElementById("rl-address-val");
  const srcSubEl = document.getElementById("rl-source-sub");
  const statusEl = document.getElementById("rl-status-line");
  const fallbackCoordsEl = document.getElementById("rl-fallback-coords");
  const mapEl = document.getElementById("rider-check-map");
  const fallbackEl = document.getElementById("rider-check-fallback");
  const refreshBtn = document.getElementById("rl-refresh-btn");
  const cancelBtn = document.getElementById("rl-cancel-btn");

  let activeRequest = null;
  let modalMap = null;
  let modalMapReady = false;
  let hostMarker = null;
  let riderMarker = null;
  let travelRafId = null;
  let lastTargetSample = null;
  let estimatedSpeedMps = 5.5; // ~20 km/h typical Pune two-wheeler pace
  const prefersReducedMotion =
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

  const stopTravelAnimation = () => {
    if (travelRafId !== null) {
      window.cancelAnimationFrame(travelRafId);
      travelRafId = null;
    }
  };

  const buildPolylineMetrics = (coords) => {
    const cum = [0];
    let total = 0;
    for (let i = 1; i < coords.length; i += 1) {
      total += haversineMeters(
        coords[i - 1][1],
        coords[i - 1][0],
        coords[i][1],
        coords[i][0],
      );
      cum.push(total);
    }
    return { coords, cum, total };
  };

  const samplePolylineAt = (metrics, distMeters) => {
    const { coords, cum, total } = metrics;
    if (!coords.length) return null;
    if (distMeters <= 0 || total <= 0) return coords[0];
    if (distMeters >= total) return coords[coords.length - 1];
    for (let i = 1; i < cum.length; i += 1) {
      if (cum[i] >= distMeters) {
        const segLen = cum[i] - cum[i - 1];
        const t = segLen > 0 ? (distMeters - cum[i - 1]) / segLen : 0;
        const lng = coords[i - 1][0] + (coords[i][0] - coords[i - 1][0]) * t;
        const lat = coords[i - 1][1] + (coords[i][1] - coords[i - 1][1]) * t;
        return [lng, lat];
      }
    }
    return coords[coords.length - 1];
  };

  const startRouteTravelAnimation = (
    routeCoordsFromOtherToMe,
    totalRouteMeters,
    speedMps,
    maxAdvanceMeters = 220,
  ) => {
    stopTravelAnimation();
    if (!riderMarker || !routeCoordsFromOtherToMe?.length) return;
    if (prefersReducedMotion || totalRouteMeters < 25) {
      riderMarker.setLngLat(routeCoordsFromOtherToMe[0]);
      return;
    }
    const metrics = buildPolylineMetrics(routeCoordsFromOtherToMe);
    const clampedSpeed = Math.max(2.0, Math.min(12.0, speedMps || 5.5));
    // Glide up to 92% of the remaining route (or maxAdvanceMeters) over the 25s interval
    const capMeters = Math.min(metrics.total * 0.92, maxAdvanceMeters);
    const startTime = window.performance.now();

    const step = (now) => {
      if (!dialog.open || !riderMarker) {
        stopTravelAnimation();
        return;
      }
      const elapsedSec = Math.max(0, (now - startTime) / 1000);
      // Softly slow near the cap so marker eases gently instead of stopping abruptly
      const rawDist = elapsedSec * clampedSpeed;
      const easedDist =
        capMeters > 0
          ? capMeters * (1 - Math.exp(-rawDist / Math.max(capMeters, 1)))
          : 0;
      const pt = samplePolylineAt(metrics, Math.min(easedDist, capMeters));
      if (pt) {
        riderMarker.setLngLat(pt);
        const remaining = Math.max(0, totalRouteMeters - easedDist);
        if (distValEl && remaining >= 10) {
          const estMins = Math.max(
            1,
            Math.round(remaining / Math.max(clampedSpeed, 3.0) / 60),
          );
          distValEl.textContent = `${formatDistanceAway(remaining)} · ~${estMins} min`;
        }
      }
      if (elapsedSec < 28) {
        travelRafId = window.requestAnimationFrame(step);
      } else {
        stopTravelAnimation();
      }
    };
    travelRafId = window.requestAnimationFrame(step);
  };

  async function ensureModalMap(centerCoords) {
    if (!accessToken || !mapEl) return null;
    await initializeMapboxScript();
    window.mapboxgl.accessToken = accessToken;

    if (!modalMap) {
      mapEl.classList.remove("hidden");
      fallbackEl?.classList.add("hidden");
      modalMap = new window.mapboxgl.Map({
        container: mapEl,
        style: "mapbox://styles/mapbox/streets-v12",
        center: centerCoords || [73.8567, 18.5204],
        zoom: 13,
      });
      modalMap.addControl(
        new window.mapboxgl.NavigationControl({ showCompass: false }),
        "bottom-right",
      );
      await new Promise((resolve) => {
        modalMap.once("load", () => {
          modalMap.addSource("ridesync-rider-route", {
            type: "geojson",
            data: emptyRoute,
          });
          modalMap.addLayer({
            id: "ridesync-rider-route-line",
            type: "line",
            source: "ridesync-rider-route",
            layout: { "line-join": "round", "line-cap": "round" },
            paint: { "line-color": "#1A73E8", "line-width": 4.5 },
          });
          modalMapReady = true;
          resolve();
        });
      });
    }
    window.requestAnimationFrame(() => modalMap.resize());
    return modalMap;
  }

  async function refreshModal({
    fetchFreshHostGps = false,
    background = false,
  } = {}) {
    if (!activeRequest) return;
    const { url, riderName, pickupPoint, cancelUrl, cancelRoute } =
      activeRequest;
    if (!background) {
      subtitleEl.textContent = `${riderName} · Pickup: ${pickupPoint}`;
      distValEl.textContent = "Checking…";
      distSubEl.textContent = "Fetching device GPS and rider location…";
      addrValEl.textContent = pickupPoint || "Locating rider…";
      srcSubEl.textContent = "Checking rider coordinates…";
      statusEl.textContent = "";
      refreshBtn.disabled = true;
    }

    if (cancelBtn) {
      if (cancelUrl) {
        cancelBtn.hidden = false;
        cancelBtn.dataset.cancelUrl = cancelUrl;
        cancelBtn.dataset.cancelRoute = cancelRoute || pickupPoint;
      } else {
        cancelBtn.hidden = true;
      }
    }

    let hostPos = lastDevicePosition;
    if ((fetchFreshHostGps || !hostPos) && "geolocation" in navigator) {
      try {
        const pos = await getCurrentBrowserPosition(fetchFreshHostGps);
        hostPos = {
          lat: Number(pos.coords.latitude.toFixed(6)),
          lng: Number(pos.coords.longitude.toFixed(6)),
          accuracy: pos.coords.accuracy,
        };
        lastDevicePosition = hostPos;
        updateHostDistancePills();
      } catch {
        // Keep lastDevicePosition if available, otherwise proceed without host GPS
      }
    }

    const isPassengerMode = Boolean(cancelUrl);
    const fetchUrl = new URL(url, window.location.origin);
    if (hostPos) {
      if (isPassengerMode) {
        fetchUrl.searchParams.set("rider_lat", String(hostPos.lat));
        fetchUrl.searchParams.set("rider_lng", String(hostPos.lng));
      } else {
        fetchUrl.searchParams.set("host_lat", String(hostPos.lat));
        fetchUrl.searchParams.set("host_lng", String(hostPos.lng));
      }
    }

    try {
      const response = await fetch(fetchUrl, {
        cache: "no-store",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      const data = await response.json();
      if (!response.ok || !data.ok) {
        throw new Error(data.error || "Unable to fetch rider location.");
      }

      const viewingAsRider = data.viewer_role === "rider" || isPassengerMode;
      const otherLabel = viewingAsRider
        ? `Host ${data.host_name || "Captain"}`
        : `Rider ${data.rider_name}`;
      let rLat = viewingAsRider ? data.host_lat : data.rider_lat;
      let rLng = viewingAsRider ? data.host_lng : data.rider_lng;
      let updatedAtValue = viewingAsRider
        ? data.host_updated_at
        : data.updated_at;
      let sourceText = viewingAsRider
        ? Number.isFinite(data.host_lat)
          ? "Live host device GPS"
          : "Waiting for host live GPS"
        : data.location_source === "live_gps"
          ? "Live rider device GPS"
          : data.location_source === "pickup_point"
            ? "Selected pickup location"
            : "Lookup from pickup address";

      if (
        !viewingAsRider &&
        (!Number.isFinite(rLat) || !Number.isFinite(rLng)) &&
        data.pickup_point
      ) {
        const geocoded = await forwardGeocodeQuery(data.pickup_point);
        if (geocoded) {
          rLng = geocoded[0];
          rLat = geocoded[1];
          sourceText = `Matched from pickup "${data.pickup_point}"`;
        }
      }

      if (Number.isFinite(rLat) && Number.isFinite(rLng)) {
        const reverseLabel = await reverseGeocodeCoordinates(rLng, rLat);
        addrValEl.textContent =
          reverseLabel ||
          data.pickup_point ||
          `${rLat.toFixed(4)}, ${rLng.toFixed(4)}`;
        const timeText = updatedAtValue
          ? ` · updated ${new Date(updatedAtValue).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
          : "";
        srcSubEl.textContent = `${sourceText}${timeText}`;
        if (fallbackCoordsEl) {
          fallbackCoordsEl.textContent = `${otherLabel}: ${rLat.toFixed(4)}° N, ${rLng.toFixed(4)}° E`;
        }

        let straightMeters = data.distance_meters;
        if (hostPos && !Number.isFinite(straightMeters)) {
          straightMeters = haversineMeters(
            hostPos.lat,
            hostPos.lng,
            rLat,
            rLng,
          );
        }

        if (hostPos && Number.isFinite(straightMeters)) {
          distValEl.textContent = formatDistanceAway(straightMeters);
          distSubEl.textContent = "Straight-line distance from your device";
        } else {
          distValEl.textContent = "Host GPS needed";
          distSubEl.textContent =
            "Allow browser location access to measure distance from you.";
        }

        if (accessToken && mapEl) {
          try {
            const map = await ensureModalMap([rLng, rLat]);
            if (map && modalMapReady) {
              const nowMs = Date.now();
              if (lastTargetSample) {
                const dtSec = (nowMs - lastTargetSample.t) / 1000;
                const movedM = haversineMeters(
                  lastTargetSample.lat,
                  lastTargetSample.lng,
                  rLat,
                  rLng,
                );
                if (dtSec >= 3 && movedM >= 15) {
                  const measured = movedM / dtSec;
                  estimatedSpeedMps = Math.max(2.0, Math.min(12.0, measured));
                }
              }
              lastTargetSample = { lat: rLat, lng: rLng, t: nowMs };

              if (!riderMarker) {
                riderMarker = new window.mapboxgl.Marker({
                  element: createStandingUserMarkerElement(),
                  anchor: "bottom",
                  offset: [0, 5],
                });
              }
              riderMarker.setLngLat([rLng, rLat]).addTo(map);

              let routeCoordsFromOther = null;
              let routeDistanceMeters = straightMeters;
              map.getSource("ridesync-rider-route")?.setData(emptyRoute);
              if (hostPos) {
                if (!hostMarker) {
                  hostMarker = new window.mapboxgl.Marker({
                    element: createHostMarkerElement(),
                    anchor: "center",
                  });
                }
                hostMarker.setLngLat([hostPos.lng, hostPos.lat]).addTo(map);

                const routeUrl = new URL(
                  `https://api.mapbox.com/directions/v5/mapbox/driving/${hostPos.lng},${hostPos.lat};${rLng},${rLat}`,
                );
                routeUrl.searchParams.set("alternatives", "false");
                routeUrl.searchParams.set("geometries", "geojson");
                routeUrl.searchParams.set("overview", "full");
                routeUrl.searchParams.set("access_token", accessToken);
                try {
                  const dirPayload = await fetchJson(routeUrl);
                  const route = dirPayload.routes?.[0];
                  if (route?.geometry?.coordinates?.length) {
                    map.getSource("ridesync-rider-route")?.setData({
                      type: "Feature",
                      properties: {},
                      geometry: route.geometry,
                    });
                    // Route runs host->other, so reverse to animate other->host smoothly
                    routeCoordsFromOther = route.geometry.coordinates
                      .slice()
                      .reverse();
                    if (Number.isFinite(route.distance)) {
                      routeDistanceMeters = route.distance;
                      if (
                        Number.isFinite(route.duration) &&
                        route.duration > 10
                      ) {
                        const routeAvgSpeed = route.distance / route.duration;
                        if (routeAvgSpeed >= 2.0 && routeAvgSpeed <= 13.0) {
                          estimatedSpeedMps = routeAvgSpeed;
                        }
                      }
                      const mins = Number.isFinite(route.duration)
                        ? ` · ~${Math.max(1, Math.round(route.duration / 60))} min`
                        : "";
                      distValEl.textContent = `${formatDistanceAway(route.distance)}${mins}`;
                      distSubEl.textContent =
                        "Driving distance · smooth live estimate";
                    }
                  }
                } catch {
                  // Keep straight-line distance cleanly if route lookup fails
                }

                if (routeCoordsFromOther) {
                  startRouteTravelAnimation(
                    routeCoordsFromOther,
                    routeDistanceMeters,
                    estimatedSpeedMps,
                  );
                }

                const bounds = new window.mapboxgl.LngLatBounds(
                  [hostPos.lng, hostPos.lat],
                  [hostPos.lng, hostPos.lat],
                ).extend([rLng, rLat]);
                map.fitBounds(bounds, { padding: 56, maxZoom: 15 });
              } else {
                hostMarker?.remove();
                map.easeTo({ center: [rLng, rLat], zoom: 14 });
              }
            }
          } catch (mapErr) {
            console.warn("Rider check map unavailable.", mapErr);
          }
        }
        statusEl.textContent = hostPos
          ? `${otherLabel} is ${distValEl.textContent} (${sourceText}). Tap Reload map to update.`
          : `Showing ${otherLabel} at ${addrValEl.textContent}. Allow location access and tap Reload map to update distance.`;
      } else if (viewingAsRider) {
        addrValEl.textContent = data.pickup_point || "Waiting for host";
        srcSubEl.textContent = `${otherLabel} has not shared live GPS yet`;
        distValEl.textContent = "Waiting for host GPS";
        distSubEl.textContent =
          "Ask the host to open Check rider location so their live GPS updates.";
        statusEl.textContent = `Waiting for ${otherLabel}'s live device GPS. Tap Reload map to retry.`;
      } else {
        addrValEl.textContent = data.pickup_point || "Unavailable";
        srcSubEl.textContent = "Rider has not shared GPS coordinates yet";
        distValEl.textContent = "Waiting for GPS";
        distSubEl.textContent =
          "Ask the rider to tap Share live location in My Commutes.";
        statusEl.textContent =
          "Coordinates not yet shared. Pickup point: " +
          (data.pickup_point || "Unknown");
      }
    } catch (error) {
      distValEl.textContent = "Unavailable";
      statusEl.textContent = error.message || "Could not load rider location.";
    } finally {
      refreshBtn.disabled = false;
    }
  }

  let livePollTimer = null;
  const stopLivePolling = () => {
    stopTravelAnimation();
    if (livePollTimer !== null) {
      window.clearInterval(livePollTimer);
      livePollTimer = null;
    }
  };
  dialog.addEventListener("close", stopLivePolling);

  const openForButton = (btn, { fetchFreshHostGps = true } = {}) => {
    activeRequest = {
      url: btn.dataset.checkRiderUrl,
      riderName: btn.dataset.riderName || "Rider",
      pickupPoint: btn.dataset.riderPickup || "",
      cancelUrl: btn.dataset.cancelUrl || "",
      cancelRoute: btn.dataset.cancelRoute || "",
    };
    if (!dialog.open) {
      dialog.showModal();
    }
    stopLivePolling();
    refreshModal({ fetchFreshHostGps });
    // Automatically send & update live location every 25 seconds while modal is open
    livePollTimer = window.setInterval(() => {
      if (dialog.open && activeRequest) {
        refreshModal({ fetchFreshHostGps: true, background: true });
      } else {
        stopLivePolling();
      }
    }, 25000);
  };

  document.querySelectorAll(".open-rider-location-btn").forEach((btn) => {
    btn.addEventListener("click", () =>
      openForButton(btn, { fetchFreshHostGps: true }),
    );
  });

  cancelBtn?.addEventListener("click", () => {
    const cancelDlg = document.getElementById("cancel-booking-dialog");
    const cancelForm = document.getElementById("cancel-booking-form");
    const cancelDesc = document.getElementById("cancel-booking-desc");
    if (cancelDlg && cancelForm && cancelBtn.dataset.cancelUrl) {
      cancelForm.action = cancelBtn.dataset.cancelUrl;
      if (cancelDesc) {
        cancelDesc.textContent = `Cancel ride "${cancelBtn.dataset.cancelRoute}"? Your seat reopens and your split fare is refunded.`;
      }
      dialog.close();
      cancelDlg.showModal();
    }
  });

  refreshBtn?.addEventListener("click", () =>
    refreshModal({ fetchFreshHostGps: true }),
  );

  // Default screen for passengers as soon as the ride has started (until cancelled/completed)
  const autoOpenBtn = document.querySelector(
    '[data-auto-open-ride-map="true"]',
  );
  if (autoOpenBtn) {
    openForButton(autoOpenBtn, { fetchFreshHostGps: false });
  }
}

window.RideSyncMaps = {
  fillBookingCoordinateInputs(
    pickupInput,
    pickupLatEl,
    pickupLngEl,
    riderLatEl,
    riderLngEl,
  ) {
    const inputCoords = pickupInput
      ? selectedCoordinates.get(pickupInput)
      : null;
    if (pickupLatEl && pickupLngEl) {
      if (inputCoords) {
        pickupLngEl.value = String(inputCoords[0]);
        pickupLatEl.value = String(inputCoords[1]);
      } else {
        pickupLatEl.value = "";
        pickupLngEl.value = "";
      }
    }
    if (riderLatEl && riderLngEl) {
      if (lastDevicePosition) {
        riderLatEl.value = String(lastDevicePosition.lat);
        riderLngEl.value = String(lastDevicePosition.lng);
      } else {
        riderLatEl.value = "";
        riderLngEl.value = "";
      }
    }
  },
};

if (
  locationInputs.length ||
  geolocateButtons.length ||
  mapElements.length ||
  hostDistancePills.length
) {
  initializeGeolocationControls();
  runAutoGeolocation();
}

initRiderLocationSharing();
initRiderLocationModal();

if (accessToken && (mapElements.length || locationInputs.length)) {
  initializeMapboxScript()
    .then(() => {
      window.mapboxgl.accessToken = accessToken;
      mapElements.forEach(initializeMapboxMap);
      locationInputs.forEach(initializeLocationInput);

      document
        .querySelectorAll("form[data-route-preview-map]")
        .forEach((form) => {
          form.addEventListener("ridesync:location-selected", () =>
            scheduleRoutePreview(form),
          );
          form.addEventListener("ridesync:location-changed", () =>
            scheduleRoutePreview(form),
          );
          form.addEventListener("ridesync:locations-swapped", () => {
            const [origin, destination] = form.querySelectorAll(
              "[data-mapbox-location-role]",
            );
            const originCoordinates = selectedCoordinates.get(origin);
            const destinationCoordinates = selectedCoordinates.get(destination);
            selectedCoordinates.delete(origin);
            selectedCoordinates.delete(destination);
            if (destinationCoordinates)
              selectedCoordinates.set(origin, destinationCoordinates);
            if (originCoordinates)
              selectedCoordinates.set(destination, originCoordinates);
            scheduleRoutePreview(form);
          });
        });
    })
    .catch((error) => {
      console.error("Mapbox initialization failed.", error);
      document.getElementById("pune-gmap-svg")?.removeAttribute("hidden");
      document
        .getElementById("legacy-map-controls")
        ?.classList.remove("hidden");
      setMapStatus(
        "Mapbox could not initialize. Check the public token and browser restrictions.",
      );
    });
}
