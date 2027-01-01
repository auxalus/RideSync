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
      timeout: 10000,
      maximumAge: manual ? 15000 : 60000,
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
  if (!shouldAutoLocate && !mapElements.length) return;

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

function formatRouteSummary(route) {
  const distance = Number.isFinite(route.distance)
    ? `${(route.distance / 1000).toFixed(1)} km`
    : "distance unavailable";
  const duration = Number.isFinite(route.duration)
    ? `${Math.max(1, Math.round(route.duration / 60))} min`
    : "ETA unavailable";
  return `Driving-profile estimate · ${distance} · ${duration}`;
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
    trackUserLocation: true,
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

if (locationInputs.length || geolocateButtons.length || mapElements.length) {
  initializeGeolocationControls();
  runAutoGeolocation();
}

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
