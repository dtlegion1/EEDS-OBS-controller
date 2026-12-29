const COLOR_FIELDS = [
  { key: "gamma", label: "Gamma", min: -3, max: 3, step: 0.01 },
  { key: "contrast", label: "Contrast", min: -4, max: 4, step: 0.01 },
  { key: "brightness", label: "Brightness", min: -1, max: 1, step: 0.01 },
  { key: "saturation", label: "Saturation", min: -1, max: 5, step: 0.01 },
  { key: "hue_shift", label: "Hue Shift", min: -180, max: 180, step: 0.1 },
  { key: "opacity", label: "Opacity", min: 0, max: 1, step: 0.01 },
];

const state = {
  data: null,
  selectedCameraId: null,
  colorSource: null,
  draggingColor: false,
  draggingVolume: false,
  autoSceneSelection: new Set(),
  autoSelectionReady: false,
  autoSceneSignature: "",
};

const $ = (id) => document.getElementById(id);

function toast(message) {
  const el = $("toast");
  el.hidden = false;
  el.textContent = message;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 2400);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || payload.message || `Request failed (${response.status})`);
  }
  return payload;
}

function connectSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${proto}://${location.host}/ws`);
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "state") applyState(message.data);
  };
  socket.onclose = () => setTimeout(connectSocket, 1500);
}

function applyState(data) {
  state.data = data;
  if (!state.selectedCameraId) {
    state.selectedCameraId = data.ptz.selectedId || data.ptz.cameras[0]?.id || null;
  }
  if (!state.colorSource) {
    state.colorSource = data.color.sourceName || data.obs.cameras[0]?.inputName || null;
  }
  if (!state.autoSelectionReady) {
    (data.autoDirector?.sceneNames || []).forEach((name) => state.autoSceneSelection.add(name));
    state.autoSelectionReady = true;
  }
  renderStatus(data);
  renderScenes(data);
  renderPreviews(data);
  renderPtz(data);
  if (!state.draggingColor) renderColor(data);
  if (!state.draggingVolume) renderAudio(data);
  renderAuto(data);
}

function renderStatus(data) {
  const obs = data.obs;
  const pill = $("obs-pill");
  pill.classList.toggle("online", obs.connected);
  pill.classList.toggle("offline", !obs.connected);
  $("obs-status").textContent = obs.connected
    ? (obs.demo ? "OBS demo connected" : `OBS ${obs.host}:${obs.port}`)
    : (obs.error || "OBS offline");

  $("stream-timer").textContent = obs.stream.timecode || "00:00:00";
  $("record-timer").textContent = obs.record.timecode || "00:00:00";
  $("stream-card").classList.toggle("live", !!obs.stream.active);
  $("record-card").classList.toggle("live", !!obs.record.active);
  $("btn-stream").textContent = obs.stream.active ? "Stop Stream" : "Start Stream";
  $("btn-record").textContent = obs.record.active ? "Stop Record" : "Start Record";
  $("studio-mode").checked = !!obs.studioMode;
}

function renderScenes(data) {
  const grid = $("scene-grid");
  const scenes = data.obs.scenes || [];
  grid.innerHTML = scenes.map((name) => {
    const program = name === data.obs.programScene;
    const preview = data.obs.studioMode && name === data.obs.previewScene;
    const inCycle = state.autoSceneSelection.has(name);
    const cls = ["scene-btn", program ? "program" : "", preview ? "preview" : "", inCycle ? "in-cycle" : ""].join(" ");
    const tag = program ? "PROGRAM" : preview ? "PREVIEW" : "CUT";
    const cycle = inCycle ? `<span class="tag cycle">IN CYCLE</span>` : "";
    return `<button class="${cls}" data-scene="${escapeHtml(name)}" type="button">${escapeHtml(name)}<span class="tag">${tag}</span>${cycle}</button>`;
  }).join("") || `<p class="hint">No OBS scenes yet. Connect OBS to load the switcher.</p>`;
}

function renderPreviews(data) {
  const strip = $("preview-strip");
  const cameras = data.obs.cameras || [];
  strip.innerHTML = cameras.map((cam) => {
    const src = data.previews[cam.inputName];
    const img = src
      ? `<img alt="${escapeHtml(cam.inputName)}" src="${src}" />`
      : `<div class="ph">Waiting for ${escapeHtml(cam.inputName)}</div>`;
    const active = cam.inputName === state.colorSource ? "active" : "";
    return `<article class="preview-card ${active}" data-source="${escapeHtml(cam.inputName)}">${img}<footer><strong>${escapeHtml(cam.inputName)}</strong><span class="hint">preview</span></footer></article>`;
  }).join("") || `<p class="hint">Camera previews appear when OBS sources are available.</p>`;
}

function currentCamera() {
  return (state.data?.ptz.cameras || []).find((cam) => cam.id === state.selectedCameraId);
}

function renderPtz(data) {
  const tabs = $("camera-tabs");
  tabs.innerHTML = (data.ptz.cameras || []).map((cam) => {
    const active = cam.id === state.selectedCameraId ? "active" : "";
    return `<button class="${active}" data-camera="${escapeHtml(cam.id)}" type="button">${escapeHtml(cam.name)}</button>`;
  }).join("");

  const camera = currentCamera();
  const labels = camera?.presetLabels || {};
  const saveMode = $("preset-save-mode").checked;
  $("preset-grid").innerHTML = Array.from({ length: 9 }, (_, i) => {
    const n = i + 1;
    const label = labels[String(n)] || `Preset ${n}`;
    return `<button data-preset="${n}" type="button"><strong>${n}</strong><small>${escapeHtml(label)}</small>${saveMode ? "<small>SAVE</small>" : ""}</button>`;
  }).join("");
}

function renderColor(data) {
  const select = $("color-source");
  const cameras = data.obs.cameras || [];
  select.innerHTML = cameras.map((cam) => `<option value="${escapeHtml(cam.inputName)}">${escapeHtml(cam.inputName)}</option>`).join("");
  if (state.colorSource) select.value = state.colorSource;
  $("color-enabled").checked = !!data.color.enabled;

  const wrap = $("color-sliders");
  if (!wrap.dataset.ready) {
    wrap.innerHTML = COLOR_FIELDS.map((field) => `
      <label>${field.label}
        <input type="range" data-color="${field.key}" min="${field.min}" max="${field.max}" step="${field.step}" />
        <span data-color-val="${field.key}">0</span>
      </label>`).join("");
    wrap.dataset.ready = "1";
  }
  COLOR_FIELDS.forEach((field) => {
    const input = wrap.querySelector(`[data-color="${field.key}"]`);
    if (document.activeElement === input) return;
    const value = Number(data.color.settings?.[field.key] ?? 0);
    input.value = value;
    wrap.querySelector(`[data-color-val="${field.key}"]`).textContent = value.toFixed(2);
  });

  const presets = data.color.presets || {};
  $("color-presets").innerHTML = Object.keys(presets).map((name) =>
    `<button class="chip" data-color-preset="${escapeHtml(name)}" type="button">${escapeHtml(name)}</button>`
  ).join("") || `<span class="hint">No saved color presets for this camera.</span>`;
}

function renderAudio(data) {
  const mixer = $("audio-mixer");
  const rows = data.obs.audio || [];
  mixer.innerHTML = rows.map((row) => `
    <div class="audio-row ${row.muted ? "muted" : ""}">
      <div>
        <strong>${escapeHtml(row.inputName)}</strong>
        <input type="range" min="0" max="1" step="0.01" value="${row.volumeMul}" data-volume="${escapeHtml(row.inputName)}" />
      </div>
      <button data-mute="${escapeHtml(row.inputName)}" type="button">${row.muted ? "Unmute" : "Mute"}</button>
    </div>
  `).join("") || `<p class="hint">Audio inputs appear when OBS is connected.</p>`;
}

function selectedAutoScenes() {
  return [...state.autoSceneSelection];
}

function renderAuto(data) {
  const auto = data.autoDirector || {};
  const scenes = data.obs.scenes || [];
  if (!state.autoSelectionReady) {
    (auto.sceneNames || []).forEach((name) => state.autoSceneSelection.add(name));
    state.autoSelectionReady = true;
  }
  for (const name of [...state.autoSceneSelection]) {
    if (!scenes.includes(name)) state.autoSceneSelection.delete(name);
  }
  $("auto-enabled").checked = !!auto.enabled;
  $("auto-interval").value = auto.intervalSeconds || 20;
  $("auto-interval-val").textContent = `${auto.intervalSeconds || 20}s`;
  const signature = scenes.join("\n") + "|" + selectedAutoScenes().slice().sort().join("\n");
  if (signature !== state.autoSceneSignature) {
    state.autoSceneSignature = signature;
    $("auto-scenes").innerHTML = scenes.map((name) => {
      const selected = state.autoSceneSelection.has(name);
      const checked = selected ? "checked" : "";
      const selectedClass = selected ? " selected" : "";
      return `<button class="auto-scene-check${selectedClass}" type="button" data-auto-scene="${escapeHtml(name)}" aria-pressed="${selected ? "true" : "false"}"><span class="box" aria-hidden="true"></span><span class="name">${escapeHtml(name)}</span></button>`;
    }).join("") || `<p class="hint">OBS scenes will appear here when connected.</p>`;
  }
  const count = state.autoSceneSelection.size;
  if (!auto.enabled) {
    $("auto-status").textContent = count < 2
      ? `Manual control. ${count} scene${count === 1 ? "" : "s"} checked for the cycle. Check at least two, then turn Auto-Switch on.`
      : `Manual control. ${count} scenes checked for the cycle. Auto-Switch can be turned on.`;
  } else if (auto.paused) {
    $("auto-status").textContent = "Auto-Director paused after a manual scene click. Press Resume Auto-Director to continue cycling.";
  } else {
    $("auto-status").textContent = `Cycling ${count} checked scenes · next switch in ${auto.remainingSeconds ?? "?"}s`;
  }
  $("btn-auto-resume").disabled = !(auto.enabled && auto.paused);
}

async function persistAutoCycle() {
  const payload = await api("/api/auto/config", {
    method: "POST",
    body: JSON.stringify({
      intervalSeconds: Number($("auto-interval").value),
      sceneNames: selectedAutoScenes(),
    }),
  });
  return payload;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function sendPtz(path, body) {
  try {
    await api(path, { method: "POST", body: JSON.stringify(body) });
  } catch (err) {
    $("ptz-status").textContent = err.message;
    toast(err.message);
  }
}

function bindHold(selector, startFn, stopFn) {
  document.querySelectorAll(selector).forEach((button) => {
    const start = (event) => { event.preventDefault(); startFn(button); };
    const stop = (event) => { event.preventDefault(); stopFn(button); };
    button.addEventListener("pointerdown", start);
    button.addEventListener("pointerup", stop);
    button.addEventListener("pointerleave", stop);
    button.addEventListener("pointercancel", stop);
  });
}

function bindUi() {
  $("btn-reconnect").onclick = () => api("/api/obs/reconnect", { method: "POST" }).catch((e) => toast(e.message));
  $("btn-stream").onclick = () => {
    const active = !state.data?.obs.stream.active;
    api("/api/obs/stream", { method: "POST", body: JSON.stringify({ active }) }).catch((e) => toast(e.message));
  };
  $("btn-record").onclick = () => {
    const active = !state.data?.obs.record.active;
    api("/api/obs/record", { method: "POST", body: JSON.stringify({ active }) }).catch((e) => toast(e.message));
  };
  $("studio-mode").onchange = (event) => {
    api("/api/obs/studio-mode", { method: "POST", body: JSON.stringify({ enabled: event.target.checked }) }).catch((e) => toast(e.message));
  };
  $("btn-transition").onclick = () => api("/api/obs/transition", { method: "POST" }).catch((e) => toast(e.message));

  $("scene-grid").onclick = (event) => {
    const button = event.target.closest("[data-scene]");
    if (!button) return;
    const sceneName = button.dataset.scene;
    // Always take the scene live. Studio Mode preview-only clicks left Program unchanged.
    api("/api/obs/scene/program", { method: "POST", body: JSON.stringify({ sceneName }) })
      .catch((e) => toast(e.message));
  };

  $("preview-strip").onclick = (event) => {
    const card = event.target.closest("[data-source]");
    if (!card) return;
    state.colorSource = card.dataset.source;
    api(`/api/obs/color?sourceName=${encodeURIComponent(state.colorSource)}`).then((color) => {
      if (state.data) {
        state.data.color = color;
        renderColor(state.data);
        renderPreviews(state.data);
      }
    }).catch((e) => toast(e.message));
  };

  $("camera-tabs").onclick = (event) => {
    const button = event.target.closest("[data-camera]");
    if (!button) return;
    state.selectedCameraId = button.dataset.camera;
    api("/api/ptz/select", { method: "POST", body: JSON.stringify({ cameraId: state.selectedCameraId }) }).catch(() => {});
    renderPtz(state.data);
  };

  $("ptz-speed").oninput = (event) => { $("ptz-speed-val").textContent = event.target.value; };

  bindHold("#ptz-pad [data-dir]", (button) => {
    const speed = Number($("ptz-speed").value);
    sendPtz("/api/ptz/move", {
      cameraId: state.selectedCameraId,
      direction: button.dataset.dir,
      panSpeed: speed,
      tiltSpeed: Math.max(1, Math.round(speed * 14 / 18)),
    });
  }, () => {
    sendPtz("/api/ptz/move", { cameraId: state.selectedCameraId, direction: "stop", panSpeed: 1, tiltSpeed: 1 });
  });

  bindHold(".hold-zoom", (button) => {
    sendPtz("/api/ptz/zoom", { cameraId: state.selectedCameraId, action: button.dataset.zoom, speed: 4 });
  }, () => sendPtz("/api/ptz/zoom", { cameraId: state.selectedCameraId, action: "stop", speed: 0 }));

  bindHold(".hold-focus", (button) => {
    sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: button.dataset.focus, speed: 4 });
  }, () => sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: "stop", speed: 0 }));

  $("btn-af").onclick = () => sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: "auto" });
  $("btn-home").onclick = () => sendPtz("/api/ptz/home", { cameraId: state.selectedCameraId });

  $("preset-grid").onclick = (event) => {
    const button = event.target.closest("[data-preset]");
    if (!button) return;
    const action = $("preset-save-mode").checked ? "save" : "recall";
    sendPtz("/api/ptz/preset", { cameraId: state.selectedCameraId, action, number: Number(button.dataset.preset) });
    $("ptz-status").textContent = `${action === "save" ? "Saved" : "Recalled"} preset ${button.dataset.preset}`;
  };
  $("preset-save-mode").onchange = () => renderPtz(state.data);

  $("color-source").onchange = (event) => {
    state.colorSource = event.target.value;
    api(`/api/obs/color?sourceName=${encodeURIComponent(state.colorSource)}`).then((color) => {
      if (state.data) { state.data.color = color; renderColor(state.data); }
    }).catch((e) => toast(e.message));
  };
  $("color-enabled").onchange = (event) => {
    api("/api/obs/filter/enabled", {
      method: "POST",
      body: JSON.stringify({ sourceName: state.colorSource, enabled: event.target.checked }),
    }).catch((e) => toast(e.message));
  };
  $("btn-neutral").onclick = () => {
    api("/api/obs/color/reset", { method: "POST", body: JSON.stringify({ sourceName: state.colorSource, presetName: "neutral" }) })
      .then((color) => { if (state.data) { state.data.color = color; renderColor(state.data); } })
      .catch((e) => toast(e.message));
  };
  $("color-sliders").addEventListener("pointerdown", () => { state.draggingColor = true; });
  $("color-sliders").addEventListener("pointerup", () => { state.draggingColor = false; });
  $("color-sliders").addEventListener("input", (event) => {
    const key = event.target.dataset.color;
    if (!key) return;
    const value = Number(event.target.value);
    $("color-sliders").querySelector(`[data-color-val="${key}"]`).textContent = value.toFixed(2);
    if (state.data?.color?.settings) state.data.color.settings[key] = value;
    api("/api/obs/color", {
      method: "POST",
      body: JSON.stringify({ sourceName: state.colorSource, [key]: value }),
    }).catch((e) => toast(e.message));
  });
  $("btn-save-color").onclick = () => {
    const presetName = $("color-preset-name").value.trim();
    if (!presetName) return toast("Enter a preset name");
    api("/api/obs/color/preset/save", {
      method: "POST",
      body: JSON.stringify({ sourceName: state.colorSource, presetName }),
    }).then((color) => { if (state.data) { state.data.color = color; renderColor(state.data); } })
      .catch((e) => toast(e.message));
  };
  $("color-presets").onclick = (event) => {
    const button = event.target.closest("[data-color-preset]");
    if (!button) return;
    api("/api/obs/color/preset/recall", {
      method: "POST",
      body: JSON.stringify({ sourceName: state.colorSource, presetName: button.dataset.colorPreset }),
    }).then((color) => { if (state.data) { state.data.color = color; renderColor(state.data); } })
      .catch((e) => toast(e.message));
  };

  $("audio-mixer").addEventListener("pointerdown", () => { state.draggingVolume = true; });
  $("audio-mixer").addEventListener("pointerup", () => { state.draggingVolume = false; });
  $("audio-mixer").onclick = (event) => {
    const button = event.target.closest("[data-mute]");
    if (!button) return;
    api("/api/obs/audio/mute", { method: "POST", body: JSON.stringify({ inputName: button.dataset.mute }) }).catch((e) => toast(e.message));
  };
  $("audio-mixer").addEventListener("input", (event) => {
    const name = event.target.dataset.volume;
    if (!name) return;
    api("/api/obs/audio/volume", {
      method: "POST",
      body: JSON.stringify({ inputName: name, volumeMul: Number(event.target.value) }),
    }).catch((e) => toast(e.message));
  });

  $("auto-interval").oninput = (event) => { $("auto-interval-val").textContent = `${event.target.value}s`; };
  $("auto-scenes").addEventListener("click", async (event) => {
    const chip = event.target.closest("[data-auto-scene]");
    if (!chip) return;
    event.preventDefault();
    const name = chip.getAttribute("data-auto-scene");
    if (!name) return;
    if (state.autoSceneSelection.has(name)) state.autoSceneSelection.delete(name);
    else state.autoSceneSelection.add(name);
    state.autoSceneSignature = "";
    if (state.data) {
      renderScenes(state.data);
      renderAuto(state.data);
    }
    try {
      await persistAutoCycle();
      if (state.data?.autoDirector?.enabled && selectedAutoScenes().length < 2) {
        await api("/api/auto/disable", { method: "POST" });
        toast("Auto-Switch turned off because fewer than two cycle scenes are checked.");
      }
    } catch (err) { toast(err.message); }
  });
  $("btn-auto-save").onclick = async () => {
    try {
      await persistAutoCycle();
      toast("Auto-Director cycle saved");
    } catch (err) { toast(err.message); }
  };
  $("auto-enabled").onchange = async (event) => {
    try {
      if (event.target.checked) {
        const sceneNames = selectedAutoScenes();
        if (sceneNames.length < 2) {
          event.target.checked = false;
          toast("Check at least two scenes in the Auto-Director list, then turn Auto-Switch on. Scene buttons still switch OBS.");
          return;
        }
        await persistAutoCycle();
        await api("/api/auto/enable", { method: "POST" });
      } else {
        await api("/api/auto/disable", { method: "POST" });
      }
    } catch (err) {
      event.target.checked = false;
      toast(err.message);
    }
  };
  $("btn-auto-resume").onclick = () => api("/api/auto/resume", { method: "POST" }).catch((e) => toast(e.message));

  $("btn-settings").onclick = () => openSettings();
  $("settings-form").addEventListener("submit", async (event) => {
    if (event.submitter?.id !== "btn-save-settings") return;
    event.preventDefault();
    try {
      const cameras = [...$("roster-editor").querySelectorAll(".roster-row")].map((row, index) => ({
        id: row.dataset.id || `ptz${index + 1}`,
        name: row.querySelector("[name=name]").value,
        ip: row.querySelector("[name=ip]").value,
        obsSource: row.querySelector("[name=obsSource]").value,
        presetLabels: currentCamera()?.presetLabels || {},
      }));
      const payload = {
        obsHost: $("set-host").value,
        obsPort: Number($("set-port").value),
        viscaFraming: $("set-framing").value,
      };
      if ($("set-password").value) payload.obsPassword = $("set-password").value;
      await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
      await api("/api/ptz/cameras", { method: "POST", body: JSON.stringify({ cameras }) });
      $("settings-dialog").close();
      toast("Settings saved");
    } catch (err) { toast(err.message); }
  });
}

async function openSettings() {
  const settings = await api("/api/settings");
  $("set-host").value = settings.obsHost;
  $("set-port").value = settings.obsPort;
  $("set-password").value = "";
  $("set-framing").value = settings.viscaFraming || "sony";
  $("roster-editor").innerHTML = (settings.cameras || []).map((cam) => `
    <div class="roster-row" data-id="${escapeHtml(cam.id)}">
      <input name="name" value="${escapeHtml(cam.name)}" />
      <input name="ip" value="${escapeHtml(cam.ip)}" />
      <input name="obsSource" value="${escapeHtml(cam.obsSource || cam.name)}" />
    </div>`).join("");
  $("settings-dialog").showModal();
}

bindUi();
connectSocket();
api("/api/state").then(applyState).catch((err) => toast(err.message));
