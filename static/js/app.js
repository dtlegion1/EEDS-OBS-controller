const state = {
  data: null,
  selectedCameraId: null,
  selectedPreset: 1,
  presetEditorKey: "",
  cycleShots: [],
  cycleReady: false,
  cycleSignature: "",
};

const $ = (id) => document.getElementById(id);

function toast(message) {
  const el = $("toast");
  el.hidden = false;
  el.textContent = message;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 2600);
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : `Request failed (${response.status})`);
  return payload;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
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
  if (!state.selectedCameraId) state.selectedCameraId = data.selectedCameraId || data.cameras[0]?.id || null;
  if (!state.cycleReady) {
    state.cycleShots = (data.autoDirector.shots || []).map((shot) => ({ ...shot }));
    state.cycleReady = true;
  }
  renderStatus(data);
  renderDirector(data);
  renderCameras(data);
  renderPtz(data);
}

function renderStatus(data) {
  const obs = data.obs;
  $("obs-pill").classList.toggle("online", !!obs.connected);
  $("obs-status").textContent = obs.connected ? (data.demo ? "OBS demo connected" : `OBS ${obs.host}`) : (obs.error || "OBS offline");
  const program = data.cameras.find((cam) => cam.onProgram);
  const preview = data.cameras.find((cam) => cam.onPreview);
  $("onair-status").textContent = `Program: ${program ? program.name : (obs.programScene || "—")}${preview ? ` · Preview: ${preview.name}` : ""}`;
  const status = data.autoDirector.status || "off";
  $("director-pill").textContent = status === "on" ? "Director ON" : status === "paused" ? "Director PAUSED" : "Director OFF";
  $("director-pill").className = `director-pill ${status === "off" ? "" : status}`;
}

function shotKey(shot) {
  return `${shot.cameraId}:${shot.preset || ""}`;
}

function renderDirector(data) {
  const auto = data.autoDirector || {};
  $("auto-min").value = auto.minSeconds || 12;
  $("auto-max").value = auto.maxSeconds || 28;
  const selected = new Set(state.cycleShots.map(shotKey));
  const signature = data.cameras.map((cam) => `${cam.id}:${JSON.stringify(cam.presetLabels || {})}`).join(",") + "|" + state.cycleShots.map(shotKey).sort().join(",");
  if (signature !== state.cycleSignature) {
    state.cycleSignature = signature;
    $("cycle-list").innerHTML = data.cameras.map((cam) => {
      const shot = state.cycleShots.find((item) => item.cameraId === cam.id);
      const checked = shot ? "checked" : "";
      let preset = "";
      if (cam.kind === "ptz") {
        const options = [`<option value="">Current position</option>`].concat(
          Object.entries(cam.presetLabels || {}).map(([num, label]) =>
            `<option value="${num}" ${String(shot?.preset || "") === String(num) ? "selected" : ""}>${escapeHtml(label)}</option>`
          )
        ).join("");
        preset = `<select data-cycle-preset-for="${escapeHtml(cam.id)}" ${shot ? "" : "disabled"}>${options}</select>`;
      }
      return `<div class="cycle-item${shot ? " selected" : ""}"><button class="cycle-check" type="button" data-cycle-camera="${escapeHtml(cam.id)}" aria-pressed="${shot ? "true" : "false"}"><span class="box" aria-hidden="true"></span><span>${escapeHtml(cam.name)}</span></button>${preset}</div>`;
    }).join("");
  }
  const status = auto.status || "off";
  $("director-title").textContent = status === "on" ? "Auto Director ON" : status === "paused" ? "Auto Director PAUSED" : "Auto Director OFF";
  $("btn-director").textContent = auto.enabled ? "Turn Director OFF" : "Turn Director ON";
  $("btn-resume").disabled = !(auto.enabled && auto.paused);
  if (status === "on") $("director-status").textContent = `Cycling selected shots. Next cut in ${auto.remainingSeconds ?? "?"}s. A PTZ camera is skipped while it is moving.`;
  else if (status === "paused") $("director-status").textContent = "Paused after a manual take. Press Resume to continue.";
  else $("director-status").textContent = `${state.cycleShots.length} shot${state.cycleShots.length === 1 ? "" : "s"} selected. Check at least two, then turn the director on.`;
}

function renderCameras(data) {
  $("camera-grid").innerHTML = data.cameras.map((cam) => {
    const img = cam.preview ? `<img alt="${escapeHtml(cam.name)}" src="${cam.preview}" />` : `<div class="ph">Waiting for preview</div>`;
    const badges = [
      cam.onProgram ? `<span class="badge program">ON AIR</span>` : "",
      cam.onPreview ? `<span class="badge preview">PREVIEW</span>` : "",
      cam.moving ? `<span class="badge moving">MOVING</span>` : "",
      `<span class="badge">${cam.kind === "ptz" ? "PTZ" : "FIXED"}</span>`,
    ].join("");
    return `<article class="camera-card ${cam.onProgram ? "on-program" : ""} ${cam.onPreview ? "on-preview" : ""}" data-camera="${escapeHtml(cam.id)}">
      ${img}
      <div class="body">
        <strong>${escapeHtml(cam.name)}</strong>
        <div class="badges">${badges}</div>
        <button data-take="${escapeHtml(cam.id)}" type="button">Take</button>
      </div>
    </article>`;
  }).join("");
}

function currentCamera() {
  return (state.data?.cameras || []).find((cam) => cam.id === state.selectedCameraId);
}

function cameraAccentClass(cameraId) {
  if (cameraId === "ptz1" || cameraId === "ptz2" || cameraId === "ptz3") return `cam-${cameraId}`;
  return "cam-other";
}

function cameraDisplayName(cam) {
  if (!cam) return "PTZ";
  return cam.role ? `${cam.name} (${cam.role})` : cam.name;
}

function presetCount() {
  return Number(state.data?.presetCount || state.data?.settings?.presetCount || 9);
}

function labelsForCamera(cam) {
  if (!cam) return {};
  const store = state.data?.presetLabelsByCamera || state.data?.settings?.presetLabelsByCamera || {};
  if (cam.presetLabels && Object.keys(cam.presetLabels).length) return cam.presetLabels;
  return store[cam.id] || {};
}

function selectCamera(cameraId) {
  state.selectedCameraId = cameraId;
  api("/api/ptz/select", { method: "POST", body: JSON.stringify({ cameraId }) }).catch(() => {});
  if (state.data) renderPtz(state.data);
}

function renderPtz(data) {
  const cam = currentCamera();
  const panel = $("ptz-panel");
  if (!cam || cam.kind !== "ptz") {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  $("ptz-title").textContent = `${cameraDisplayName(cam)} controls`;
  $("ptz-moving").textContent = cam.moving ? "Moving — director will not cut to this camera yet" : "";

  const presetPanel = $("preset-panel");
  presetPanel.className = `preset-panel ${cameraAccentClass(cam.id)}`;
  $("preset-heading").textContent = `Presets — ${cameraDisplayName(cam)}`;
  $("preset-camera-badge").textContent = cam.role ? `${cam.name} · ${cam.role}` : cam.name;
  $("preset-camera-hint").textContent = `These names belong only to ${cameraDisplayName(cam)}. Recall and save stay on this camera.`;

  const ptzCameras = (data.cameras || []).filter((item) => item.kind === "ptz");
  $("preset-camera-switch").innerHTML = ptzCameras.map((item) => {
    const active = item.id === cam.id ? "active" : "";
    return `<button class="${active}" type="button" role="tab" aria-selected="${item.id === cam.id ? "true" : "false"}" data-preset-camera="${escapeHtml(item.id)}">${escapeHtml(cameraDisplayName(item))}</button>`;
  }).join("");

  const labels = labelsForCamera(cam);
  const saveMode = $("preset-save-mode").checked;
  const count = presetCount();
  $("preset-grid").innerHTML = Array.from({ length: count }, (_, i) => {
    const n = i + 1;
    const selected = n === state.selectedPreset ? "selected" : "";
    return `<button class="${selected}" data-preset="${n}" type="button"><strong>${n}</strong><small>${escapeHtml(labels[String(n)] || `Preset ${n}`)}</small>${saveMode ? "<small>SAVE</small>" : ""}</button>`;
  }).join("");

  const editorKey = `${cam.id}:${state.selectedPreset}`;
  if (state.presetEditorKey !== editorKey) {
    $("preset-label").value = labels[String(state.selectedPreset)] || "";
    state.presetEditorKey = editorKey;
  }
}

async function sendPtz(path, body) {
  try { await api(path, { method: "POST", body: JSON.stringify(body) }); }
  catch (err) { $("ptz-status").textContent = err.message; toast(err.message); }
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

function joystickDirection(dx, dy) {
  const angle = Math.atan2(dy, dx) * 180 / Math.PI;
  if (angle >= -22.5 && angle < 22.5) return "right";
  if (angle >= 22.5 && angle < 67.5) return "downright";
  if (angle >= 67.5 && angle < 112.5) return "down";
  if (angle >= 112.5 && angle < 157.5) return "downleft";
  if (angle >= 157.5 || angle < -157.5) return "left";
  if (angle >= -157.5 && angle < -112.5) return "upleft";
  if (angle >= -112.5 && angle < -67.5) return "up";
  return "upright";
}

function bindJoystick() {
  const stick = $("joystick");
  const knob = $("joystick-knob");
  let active = false;
  let lastDir = null;
  const reset = () => { knob.style.left = "58px"; knob.style.top = "58px"; };
  const move = (event) => {
    if (!active) return;
    const rect = stick.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    let dx = event.clientX - cx;
    let dy = event.clientY - cy;
    const dist = Math.hypot(dx, dy);
    const max = rect.width / 2 - 32;
    if (dist > max) { dx = dx / dist * max; dy = dy / dist * max; }
    knob.style.left = `${rect.width / 2 + dx - 32}px`;
    knob.style.top = `${rect.height / 2 + dy - 32}px`;
    if (dist < 18) {
      if (lastDir) sendPtz("/api/ptz/move", { cameraId: state.selectedCameraId, direction: "stop", panSpeed: 1, tiltSpeed: 1 });
      lastDir = null;
      return;
    }
    const direction = joystickDirection(dx, dy);
    if (direction !== lastDir) {
      const speed = Number($("ptz-speed").value);
      sendPtz("/api/ptz/move", { cameraId: state.selectedCameraId, direction, panSpeed: speed, tiltSpeed: Math.max(1, Math.round(speed * 14 / 18)) });
      lastDir = direction;
    }
  };
  stick.addEventListener("pointerdown", (event) => {
    active = true;
    stick.setPointerCapture(event.pointerId);
    move(event);
  });
  stick.addEventListener("pointermove", move);
  const end = () => {
    if (!active) return;
    active = false;
    lastDir = null;
    reset();
    sendPtz("/api/ptz/move", { cameraId: state.selectedCameraId, direction: "stop", panSpeed: 1, tiltSpeed: 1 });
  };
  stick.addEventListener("pointerup", end);
  stick.addEventListener("pointercancel", end);
}

function bindUi() {
  $("btn-reconnect").onclick = () => api("/api/obs/reconnect", { method: "POST" }).catch((e) => toast(e.message));
  $("camera-grid").onclick = (event) => {
    const take = event.target.closest("[data-take]");
    const card = event.target.closest("[data-camera]");
    if (card) {
      selectCamera(card.dataset.camera);
    }
    if (!take) return;
    api("/api/cameras/take", { method: "POST", body: JSON.stringify({ cameraId: take.dataset.take }) }).catch((e) => toast(e.message));
  };

  $("cycle-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-cycle-camera]");
    if (!button) return;
    const cameraId = button.getAttribute("data-cycle-camera");
    const item = button.closest(".cycle-item");
    const already = state.cycleShots.some((shot) => shot.cameraId === cameraId);
    const presetValue = item.querySelector("[data-cycle-preset-for]")?.value;
    state.cycleShots = state.cycleShots.filter((shot) => shot.cameraId !== cameraId);
    if (!already) state.cycleShots.push({ cameraId, preset: presetValue ? Number(presetValue) : null });
    state.cycleSignature = "";
    try {
      await api("/api/auto/config", {
        method: "POST",
        body: JSON.stringify({ minSeconds: Number($("auto-min").value), maxSeconds: Number($("auto-max").value), shots: state.cycleShots }),
      });
    } catch (err) { toast(err.message); }
    if (state.data) renderDirector(state.data);
  });
  $("cycle-list").addEventListener("change", async (event) => {
    const presetSelect = event.target.closest("[data-cycle-preset-for]");
    if (!presetSelect) return;
    const cameraId = presetSelect.getAttribute("data-cycle-preset-for");
    const presetValue = presetSelect.value;
    state.cycleShots = state.cycleShots.map((shot) => shot.cameraId === cameraId ? { cameraId, preset: presetValue ? Number(presetValue) : null } : shot);
    state.cycleSignature = "";
    try {
      await api("/api/auto/config", {
        method: "POST",
        body: JSON.stringify({ minSeconds: Number($("auto-min").value), maxSeconds: Number($("auto-max").value), shots: state.cycleShots }),
      });
    } catch (err) { toast(err.message); }
    if (state.data) renderDirector(state.data);
  });

  $("btn-director").onclick = async () => {
    try {
      if (state.data?.autoDirector?.enabled) {
        await api("/api/auto/disable", { method: "POST" });
        return;
      }
      if (state.cycleShots.length < 2) {
        toast("Check at least two camera shots, then turn the director on.");
        return;
      }
      await api("/api/auto/config", {
        method: "POST",
        body: JSON.stringify({ minSeconds: Number($("auto-min").value), maxSeconds: Number($("auto-max").value), shots: state.cycleShots }),
      });
      await api("/api/auto/enable", { method: "POST" });
    } catch (err) { toast(err.message); }
  };
  $("btn-resume").onclick = () => api("/api/auto/resume", { method: "POST" }).catch((e) => toast(e.message));

  $("ptz-speed").oninput = (event) => { $("ptz-speed-val").textContent = event.target.value; };
  bindJoystick();
  bindHold(".hold-zoom", (button) => {
    sendPtz("/api/ptz/zoom", { cameraId: state.selectedCameraId, action: button.dataset.zoom, speed: 4 });
  }, () => sendPtz("/api/ptz/zoom", { cameraId: state.selectedCameraId, action: "stop", speed: 0 }));
  bindHold(".hold-focus", (button) => {
    sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: button.dataset.focus, speed: 4 });
  }, () => sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: "stop", speed: 0 }));
  $("btn-af").onclick = () => sendPtz("/api/ptz/focus", { cameraId: state.selectedCameraId, action: "auto" });
  $("btn-home").onclick = () => sendPtz("/api/ptz/home", { cameraId: state.selectedCameraId });
  $("preset-camera-switch").onclick = (event) => {
    const button = event.target.closest("[data-preset-camera]");
    if (!button) return;
    selectCamera(button.getAttribute("data-preset-camera"));
  };
  $("preset-grid").onclick = (event) => {
    const button = event.target.closest("[data-preset]");
    if (!button) return;
    const cam = currentCamera();
    if (!cam || cam.kind !== "ptz") return;
    state.selectedPreset = Number(button.dataset.preset);
    const action = $("preset-save-mode").checked ? "save" : "recall";
    sendPtz("/api/ptz/preset", { cameraId: cam.id, action, number: state.selectedPreset });
    const labels = labelsForCamera(cam);
    const name = labels[String(state.selectedPreset)] || `Preset ${state.selectedPreset}`;
    $("ptz-status").textContent = `${action === "save" ? "Saved" : "Recalled"} ${name} on ${cameraDisplayName(cam)}`;
    renderPtz(state.data);
  };
  $("preset-save-mode").onchange = () => renderPtz(state.data);
  $("btn-rename-preset").onclick = async () => {
    const cam = currentCamera();
    if (!cam || cam.kind !== "ptz") return;
    try {
      const updated = await api("/api/ptz/preset/label", {
        method: "POST",
        body: JSON.stringify({ cameraId: cam.id, number: state.selectedPreset, label: $("preset-label").value }),
      });
      if (state.data) {
        state.data.cameras = state.data.cameras.map((item) => item.id === updated.id ? { ...item, ...updated } : item);
        state.data.presetLabelsByCamera = {
          ...(state.data.presetLabelsByCamera || {}),
          [updated.id]: updated.presetLabels || {},
        };
        state.presetEditorKey = "";
        renderPtz(state.data);
        renderDirector(state.data);
      }
      toast(`Saved preset name for ${cameraDisplayName(cam)}`);
    } catch (err) { toast(err.message); }
  };

  $("btn-settings").onclick = () => openSettings();
  $("btn-add-camera").onclick = () => {
    const editor = $("camera-editor");
    editor.insertAdjacentHTML("beforeend", cameraEditorRow({ id: `cam${Date.now()}`, name: "", kind: "fixed", ip: "", obsScene: "", obsSource: "" }));
  };
  $("settings-form").addEventListener("submit", async (event) => {
    if (event.submitter?.id !== "btn-save-settings") return;
    event.preventDefault();
    try {
      const cameras = [...$("camera-editor").querySelectorAll(".camera-edit")].map((row) => ({
        id: row.dataset.id,
        name: row.querySelector("[name=name]").value,
        kind: row.querySelector("[name=kind]").value,
        ip: row.querySelector("[name=ip]").value,
        obsScene: row.querySelector("[name=obsScene]").value,
        obsSource: row.querySelector("[name=obsSource]").value,
        presetLabels: (state.data.cameras.find((cam) => cam.id === row.dataset.id) || {}).presetLabels || {},
      }));
      const payload = { obsHost: $("set-host").value, obsPort: Number($("set-port").value) };
      if ($("set-password").value) payload.obsPassword = $("set-password").value;
      await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
      await api("/api/cameras", { method: "POST", body: JSON.stringify({ cameras }) });
      $("settings-dialog").close();
      toast("Settings saved");
    } catch (err) { toast(err.message); }
  });
}

function cameraEditorRow(cam) {
  return `<div class="camera-edit" data-id="${escapeHtml(cam.id)}">
    <label>Name <input name="name" value="${escapeHtml(cam.name)}" /></label>
    <label>Type <select name="kind"><option value="ptz" ${cam.kind === "ptz" ? "selected" : ""}>PTZ</option><option value="fixed" ${cam.kind !== "ptz" ? "selected" : ""}>Fixed</option></select></label>
    <label>IP <input name="ip" value="${escapeHtml(cam.ip || "")}" /></label>
    <label>OBS scene <input name="obsScene" value="${escapeHtml(cam.obsScene || "")}" /></label>
    <label>OBS source <input name="obsSource" value="${escapeHtml(cam.obsSource || cam.obsScene || "")}" /></label>
    <button type="button" class="ghost" data-remove>Remove</button>
  </div>`;
}

async function openSettings() {
  const settings = await api("/api/settings");
  $("set-host").value = settings.obsHost;
  $("set-port").value = settings.obsPort;
  $("set-password").value = "";
  $("camera-editor").innerHTML = (settings.cameras || []).map(cameraEditorRow).join("");
  $("camera-editor").onclick = (event) => {
    const button = event.target.closest("[data-remove]");
    if (button) button.closest(".camera-edit").remove();
  };
  $("settings-dialog").showModal();
}

bindUi();
connectSocket();
api("/api/state").then(applyState).catch((err) => toast(err.message));
