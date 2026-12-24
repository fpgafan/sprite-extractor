(() => {
  const state = {
    sessionId: null,
    meta: null,
    chroma: { r: 0, g: 255, b: 0 },
    currentFrame: 0,
    candidateFrames: [],
    frameSprites: {},     // idx -> data URL del sprite ya procesado
    frameImageObjects: {}, // idx -> Image ya cargado de frameSprites[idx] (para la animación en vivo)
    excludedFrames: new Set(),
    previewImageObjects: [],
    lastKeyframeCount: 1,
    // Mientras el usuario no edite "Nº de frames finales" a mano, ese campo
    // sigue automáticamente el tamaño del rango (entrada/salida): así el
    // rango que se marca en el paso 2 es siempre lo que se ve en el paso 4.
    keyframeCountAuto: true,
    // Corrección manual de posición por frame: {dx, dy} en píxeles del
    // canvas final (params.size), para cualquier frame que el usuario haya
    // ajustado con las flechas del paso 4.
    frameOffsets: {},
  };

  // Límites de app.py. El input de keyframes usa el presupuesto de salida;
  // preview/extractFrames se recortan internamente en gatherParams con el
  // presupuesto de preview. El análisis del sujeto usa su propio presupuesto.
  const RESOURCE_LIMITS = {
    preview: { frames: 200, pixels: 25000000 },
    process: { frames: 500, pixels: null },
    output: { frames: 500, pixels: 50000000 },
  };

  // --- referencias DOM ---
  const stepper = document.getElementById("stepper");
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const uploadStatus = document.getElementById("upload-status");
  const videoMeta = document.getElementById("video-meta");

  const frameCanvas = document.getElementById("frame-canvas");
  const frameCtx = frameCanvas.getContext("2d", { willReadFrequently: true });

  const prevFrameBtn = document.getElementById("prev-frame-btn");
  const playBtn = document.getElementById("play-btn");
  const nextFrameBtn = document.getElementById("next-frame-btn");
  const timecode = document.getElementById("timecode");
  const setInBtn = document.getElementById("set-in-btn");
  const setOutBtn = document.getElementById("set-out-btn");
  const timeline = document.getElementById("timeline");
  const timelineSelection = document.getElementById("timeline-selection");
  const timelinePlayhead = document.getElementById("timeline-playhead");

  const startSlider = document.getElementById("start-slider");
  const startValue = document.getElementById("start-value");
  const endSlider = document.getElementById("end-slider");
  const endValue = document.getElementById("end-value");
  const rangeInfo = document.getElementById("range-info");

  const chromaSwatch = document.getElementById("chroma-swatch");
  const chromaValue = document.getElementById("chroma-value");
  const toleranceSlider = document.getElementById("tolerance-slider");
  const toleranceValue = document.getElementById("tolerance-value");
  const featherSlider = document.getElementById("feather-slider");
  const featherValue = document.getElementById("feather-value");
  const sizeSelect = document.getElementById("size-select");
  const pixelArtCheckbox = document.getElementById("pixel-art-checkbox");
  const marginSlider = document.getElementById("margin-slider");
  const marginValue = document.getElementById("margin-value");
  const cropCanvas = document.getElementById("crop-canvas");
  const cropCtx = cropCanvas.getContext("2d");
  const cropInputs = {
    x: document.getElementById("crop-x"),
    y: document.getElementById("crop-y"),
    w: document.getElementById("crop-w"),
    h: document.getElementById("crop-h"),
  };
  const cropFitBtn = document.getElementById("crop-fit-btn");
  const cropFullBtn = document.getElementById("crop-full-btn");
  const cropStatus = document.getElementById("crop-status");
  const alignCenterCheckbox = document.getElementById("align-center-checkbox");
  const stabilizeSelect = document.getElementById("stabilize-select");

  const singlePreviewCanvas = document.getElementById("single-preview-canvas");
  const singlePreviewCtx = singlePreviewCanvas.getContext("2d");
  const singlePreviewFrame = document.getElementById("single-preview-frame");

  const step4AnimCanvas = document.getElementById("step4-anim-canvas");
  const step4AnimCtx = step4AnimCanvas.getContext("2d");
  const step4AnimFpsSlider = document.getElementById("step4-anim-fps");
  const step4AnimFpsValue = document.getElementById("step4-anim-fps-value");
  const step4AnimStatus = document.getElementById("step4-anim-status");

  const allFramesCheckbox = document.getElementById("all-frames-checkbox");
  const keyframeCountField = document.getElementById("keyframe-count-field");
  const keyframeCountInput = document.getElementById("keyframe-count");
  const keyframeCountMax = document.getElementById("keyframe-count-max");
  const thumbSizeSlider = document.getElementById("thumb-size-slider");
  const thumbSizeValue = document.getElementById("thumb-size-value");
  const reextractBtn = document.getElementById("reextract-btn");
  const extractStatus = document.getElementById("extract-status");
  const frameSelectorGrid = document.getElementById("frame-selector-grid");
  const frameSelectorInfo = document.getElementById("frame-selector-info");
  const restoreExcludedBtn = document.getElementById("restore-excluded-btn");

  const gridFields = document.getElementById("grid-fields");
  const rowsInput = document.getElementById("rows-input");
  const colsInput = document.getElementById("cols-input");
  const reverseCheckbox = document.getElementById("reverse-checkbox");
  const flipHCheckbox = document.getElementById("flip-h-checkbox");

  const previewBtn = document.getElementById("preview-btn");
  const previewStatus = document.getElementById("preview-status");
  const previewResult = document.getElementById("preview-result");
  const spriteGrid = document.getElementById("sprite-grid");
  const animCanvas = document.getElementById("anim-canvas");
  const animCtx = animCanvas.getContext("2d");
  const animFpsSlider = document.getElementById("anim-fps");
  const animFpsValue = document.getElementById("anim-fps-value");
  const generateBtn = document.getElementById("generate-btn");

  const toStep3Btn = document.getElementById("to-step-3-btn");
  const backToStep2Btn = document.getElementById("back-to-step-2-btn");
  const toStep4Btn = document.getElementById("to-step-4-btn");
  const backToStep3Btn = document.getElementById("back-to-step-3-btn");
  const toStep5Btn = document.getElementById("to-step-5-btn");
  const backToStep4Btn = document.getElementById("back-to-step-4-btn");

  // --- utilidades ---
  function debounce(fn, delay) {
    let t;
    return (...args) => {
      clearTimeout(t);
      t = setTimeout(() => fn(...args), delay);
    };
  }

  function outputMode() {
    const checked = document.querySelector('input[name="output-mode"]:checked');
    return checked ? checked.value : "spritesheet";
  }

  function lastFrameIndex() {
    return state.meta ? state.meta.frame_count - 1 : 0;
  }

  function currentSpriteSize() {
    return parseInt(sizeSelect.value, 10) || 256;
  }

  function maxKeyframesForBudget(rangeCount, budget = "preview", size = currentSpriteSize()) {
    const limit = RESOURCE_LIMITS[budget] || RESOURCE_LIMITS.preview;
    const pixelCap = limit.pixels === null
      ? Infinity
      : Math.floor(limit.pixels / (size * size));
    return Math.max(1, Math.min(rangeCount, limit.frames, pixelCap));
  }

  function gatherParams(overrides = {}, { budget = "preview" } = {}) {
    const params = Object.assign(
      {
        start: Math.max(0, parseInt(startSlider.value, 10) || 0),
        end: Math.max(0, parseInt(endSlider.value, 10) || 0),
        keyframe_count: Math.max(1, parseInt(keyframeCountInput.value, 10) || state.lastKeyframeCount || 1),
        chroma_r: state.chroma.r,
        chroma_g: state.chroma.g,
        chroma_b: state.chroma.b,
        tolerance: Math.max(0, Math.min(100, parseFloat(toleranceSlider.value) || 12)),
        feather: Math.max(0, Math.min(50, parseInt(featherSlider.value, 10) || 0)),
        size: parseInt(sizeSelect.value, 10) || 256,
        output_mode: outputMode(),
        rows: Math.max(1, Math.min(50, parseInt(rowsInput.value, 10) || 1)),
        cols: Math.max(1, Math.min(50, parseInt(colsInput.value, 10) || 1)),
        excluded: Array.from(state.excludedFrames),
        reverse: reverseCheckbox.checked,
        flip_h: flipHCheckbox.checked,
        pixel_art: pixelArtCheckbox.checked,
        margin: Math.max(0, Math.min(40, parseFloat(marginSlider.value) || 8)),
        align_center: alignCenterCheckbox.checked,
        stabilize: stabilizeSelect.value,
        stabilize_ref: state.currentFrame,
        crop_x: Math.max(0, parseInt(cropInputs.x.value, 10) || 0),
        crop_y: Math.max(0, parseInt(cropInputs.y.value, 10) || 0),
        crop_w: Math.max(0, parseInt(cropInputs.w.value, 10) || 0),
        crop_h: Math.max(0, parseInt(cropInputs.h.value, 10) || 0),
        gif_fps: Math.max(1, Math.min(60, parseInt(animFpsSlider.value, 10) || 12)),
        frame_offsets: Object.fromEntries(
          Object.entries(state.frameOffsets).map(([idx, o]) => [idx, [o.dx || 0, o.dy || 0]])
        ),
      },
      overrides
    );
    const rangeCount = Math.max(1, params.end - params.start + 1);
    const maxFrames = maxKeyframesForBudget(rangeCount, budget, params.size);
    params.keyframe_count = Math.max(
      1,
      Math.min(params.keyframe_count, rangeCount, maxFrames)
    );
    return params;
  }

  function effectiveFrameCount() {
    return state.candidateFrames.filter((idx) => !state.excludedFrames.has(idx)).length;
  }

  // FastAPI devuelve `detail` como texto o, en errores de validación (422),
  // como lista de objetos: sin esto se mostraba "[object Object]".
  function errorText(err, res) {
    const d = err && err.detail;
    if (Array.isArray(d)) {
      return d.map((e) => `${(e.loc || []).slice(1).join(".")}: ${e.msg}`).join("; ");
    }
    if (res && res.status === 404 && d === "Not Found") {
      return "el servidor no reconoce esta función (¿está ejecutando una versión antigua? reinicia run.bat)";
    }
    return d || (res ? res.statusText : "Error desconocido");
  }

  async function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  // --- navegación por pasos ---
  let currentStep = 1;

  function goToStep(n) {
    currentStep = n;
    if (n !== 2) stopPlayback();
    if (n !== 4) stopStep4Animation();
    if (n !== 5) stopAnimation();
    document.querySelectorAll(".step").forEach((el) => {
      el.classList.toggle("hidden", el.id !== `step-${n}`);
    });
    stepper.querySelectorAll("li").forEach((li) => {
      const step = parseInt(li.dataset.step, 10);
      li.classList.toggle("active", step === n);
      li.classList.toggle("done", step < n);
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  toStep3Btn.addEventListener("click", () => {
    goToStep(3);
    drawCropEditor();
    updateSinglePreview();
  });
  backToStep2Btn.addEventListener("click", () => goToStep(2));
  toStep4Btn.addEventListener("click", async () => {
    goToStep(4);
    await extractFrames();
    if (currentStep !== 4) {
      stopStep4Animation();
    }
  });
  backToStep3Btn.addEventListener("click", () => goToStep(3));
  toStep5Btn.addEventListener("click", () => {
    const total = effectiveFrameCount();
    // Auto-sugerir SIEMPRE: si la cuadrícula actual es más grande que hace
    // falta (p. ej. venías con 50 sprites y ahora solo hay 4), las celdas
    // vacías aparecerían en el PNG final; si es más pequeña, el backend
    // rechazaría la generación (400).
    suggestGrid(total);
    goToStep(5);
  });
  backToStep4Btn.addEventListener("click", () => goToStep(4));

  // --- subida ---
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag");
    if (e.dataTransfer.files.length) handleUpload(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files.length) {
      const file = fileInput.files[0];
      fileInput.value = "";
      handleUpload(file);
    }
  });

  async function handleUpload(file) {
    uploadStatus.textContent = "Subiendo y extrayendo frames...";
    // Limpieza de sesión anterior en servidor si existía
    if (state.sessionId) {
      fetch(`/api/sessions/${state.sessionId}`, { method: "DELETE" }).catch(() => {});
    }
    const formData = new FormData();
    formData.append("file", file);
    let meta;
    try {
      const res = await fetch("/api/sessions", { method: "POST", body: formData });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        uploadStatus.textContent = `Error: ${errorText(err, res)}`;
        return;
      }
      meta = await res.json();
    } catch (e) {
      uploadStatus.textContent = "Error de red al subir el vídeo (¿está abierto run.bat?).";
      return;
    }

    try {
      initWorkspace(meta);
      uploadStatus.textContent = "";
    } catch (e) {
      uploadStatus.textContent =
        `Error en la página (${e.message}). Recarga con Ctrl+F5; si sigue, reinicia run.bat.`;
    }
  }

  function initWorkspace(meta) {
    state.sessionId = meta.session_id;
    state.meta = meta;
    state.candidateFrames = [];
    state.frameSprites = {};
    state.frameImageObjects = {};
    state.excludedFrames = new Set();
    state.frameOffsets = {};
    state.previewImageObjects = [];
    frameCache.clear();

    const maxIdx = meta.frame_count - 1;
    [startSlider, endSlider].forEach((s) => {
      s.min = 0;
      s.max = maxIdx;
    });
    startSlider.value = 0;
    endSlider.value = maxIdx;
    startValue.textContent = "0";
    endValue.textContent = String(maxIdx);

    videoMeta.textContent =
      `${meta.width}x${meta.height} · ${meta.fps.toFixed(2)} fps · ` +
      `${meta.frame_count} frames · ${meta.duration.toFixed(2)}s`;

    keyframeCountInput.min = 1;
    const maxKeyframes = maxKeyframesForBudget(meta.frame_count, "output");
    keyframeCountInput.max = maxKeyframes;
    keyframeCountInput.value = maxKeyframes;
    state.lastKeyframeCount = maxKeyframes;
    allFramesCheckbox.checked = true;
    applyAllFramesMode();
    updateRangeInfo();

    setChromaColor(0, 255, 0);
    loadCropPrefs();
    updateRangeInfo();
    setCurrentFrame(0);

    stepper.classList.remove("hidden");
    goToStep(2);
  }

  // --- monitor: carga y visualización de frames ---
  const frameCache = new Map();
  const MAX_CACHE = 80;
  let showToken = 0;

  function getFrameImage(index) {
    let img = frameCache.get(index);
    if (img) return img;
    img = new Image();
    img.src = `/api/sessions/${state.sessionId}/frames/${index}`;
    // Al evacuar una entrada, si es la imagen que se está dibujando ahora
    // mismo (solo pasa con cache completa: 80 imágenes), su onload
    // comprobaría la versión más tarde y nunca dibujaría: se fuerza el
    // dibujo para que el monitor no se quede con el frame anterior.
    img.onerror = () => frameCache.delete(index);
    if (frameCache.size >= MAX_CACHE) {
      const oldestKey = frameCache.keys().next().value;
      frameCache.delete(oldestKey);
      if (oldestKey === index) img.onload = () => drawFrame(img);
    }
    frameCache.set(index, img);
    return img;
  }

  function drawFrame(img) {
    if (frameCanvas.width !== img.naturalWidth || frameCanvas.height !== img.naturalHeight) {
      frameCanvas.width = img.naturalWidth;
      frameCanvas.height = img.naturalHeight;
    }
    frameCtx.drawImage(img, 0, 0);
  }

  function setCurrentFrame(index, { silent = false } = {}) {
    if (!state.sessionId) return;
    const idx = Math.max(0, Math.min(index, lastFrameIndex()));
    state.currentFrame = idx;
    updateTimecode();
    updateTimelineUI();

    const token = ++showToken;
    const img = getFrameImage(idx);
    if (img.complete && img.naturalWidth) {
      drawFrame(img);
    } else {
      img.onload = () => {
        if (token === showToken) drawFrame(img);
      };
    }
    // precarga los siguientes para que el scrub y la reproducción vayan fluidos
    for (let i = 1; i <= 5; i++) {
      const next = idx + i;
      if (next <= lastFrameIndex()) getFrameImage(next);
    }
    if (!silent) debouncedSinglePreview();
  }

  function formatTimecode(index) {
    const fps = state.meta && state.meta.fps ? state.meta.fps : 24;
    const totalSeconds = index / fps;
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = Math.floor(totalSeconds % 60);
    const centis = Math.floor((totalSeconds % 1) * 100);
    const pad = (v) => String(v).padStart(2, "0");
    return `${pad(minutes)}:${pad(seconds)}.${pad(centis)}`;
  }

  function updateTimecode() {
    timecode.textContent =
      `${formatTimecode(state.currentFrame)} · frame ${state.currentFrame} / ${lastFrameIndex()}`;
  }

  function updateTimelineUI() {
    const span = Math.max(1, lastFrameIndex());
    const start = parseInt(startSlider.value, 10);
    const end = parseInt(endSlider.value, 10);
    timelineSelection.style.left = `${(start / span) * 100}%`;
    timelineSelection.style.width = `${((end - start) / span) * 100}%`;
    timelinePlayhead.style.left = `${(state.currentFrame / span) * 100}%`;
  }

  function frameFromTimelineEvent(e) {
    const rect = timeline.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    return Math.round(ratio * lastFrameIndex());
  }

  let scrubbing = false;
  timeline.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !state.sessionId) return;
    scrubbing = true;
    try { timeline.setPointerCapture(e.pointerId); } catch (_) {}
    stopPlayback();
    setCurrentFrame(frameFromTimelineEvent(e));
  });
  timeline.addEventListener("pointermove", (e) => {
    if (scrubbing) setCurrentFrame(frameFromTimelineEvent(e), { silent: true });
  });
  const stopScrubbing = (e) => {
    if (!scrubbing) return;
    scrubbing = false;
    try { timeline.releasePointerCapture(e.pointerId); } catch (_) {}
    debouncedSinglePreview();
  };
  timeline.addEventListener("pointerup", stopScrubbing);
  timeline.addEventListener("pointercancel", stopScrubbing);

  prevFrameBtn.addEventListener("click", () => {
    stopPlayback();
    setCurrentFrame(state.currentFrame - 1);
  });
  nextFrameBtn.addEventListener("click", () => {
    stopPlayback();
    setCurrentFrame(state.currentFrame + 1);
  });

  let playTimer = null;

  function isPlaying() {
    return playTimer !== null;
  }

  function startPlayback() {
    if (!state.sessionId || isPlaying()) return;
    const start = parseInt(startSlider.value, 10);
    const end = parseInt(endSlider.value, 10);
    if (state.currentFrame < start || state.currentFrame >= end) setCurrentFrame(start, { silent: true });
    const fps = state.meta && state.meta.fps ? state.meta.fps : 24;
    playBtn.innerHTML = "&#10073;&#10073;";
    playBtn.classList.add("playing");
    playTimer = setInterval(() => {
      const next = state.currentFrame + 1;
      setCurrentFrame(next > end ? start : next, { silent: true });
    }, 1000 / fps);
  }

  function stopPlayback() {
    if (!isPlaying()) return;
    clearInterval(playTimer);
    playTimer = null;
    playBtn.innerHTML = "&#9654;";
    playBtn.classList.remove("playing");
    debouncedSinglePreview();
  }

  playBtn.addEventListener("click", () => (isPlaying() ? stopPlayback() : startPlayback()));

  setInBtn.addEventListener("click", () => {
    startSlider.value = Math.min(state.currentFrame, parseInt(endSlider.value, 10));
    onRangeChanged();
  });
  setOutBtn.addEventListener("click", () => {
    endSlider.value = Math.max(state.currentFrame, parseInt(startSlider.value, 10));
    onRangeChanged();
  });

  document.addEventListener("keydown", (e) => {
    if (currentStep !== 2 || !state.sessionId) return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    if (e.code === "Space") {
      e.preventDefault();
      isPlaying() ? stopPlayback() : startPlayback();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      stopPlayback();
      setCurrentFrame(state.currentFrame - 1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      stopPlayback();
      setCurrentFrame(state.currentFrame + 1);
    }
  });

  // --- rango de frames: mover un slider mueve el monitor ---
  function totalRangeFrames() {
    return parseInt(endSlider.value, 10) - parseInt(startSlider.value, 10) + 1;
  }

  function updateRangeInfo() {
    const n = totalRangeFrames();
    const maxKeyframes = maxKeyframesForBudget(n, "output");
    rangeInfo.textContent =
      `Rango seleccionado: ${n} frame(s) (de ${startSlider.value} a ${endSlider.value}) · ` +
      `${formatTimecode(parseInt(startSlider.value, 10))} → ${formatTimecode(parseInt(endSlider.value, 10))}`;
    keyframeCountInput.max = maxKeyframes;
    keyframeCountMax.textContent = maxKeyframes + (maxKeyframes < n ? " (límite de recursos)" : "");
    if (
      state.keyframeCountAuto ||
      parseInt(keyframeCountInput.value, 10) > maxKeyframes ||
      !keyframeCountInput.value
    ) {
      keyframeCountInput.value = maxKeyframes;
    }
    state.lastKeyframeCount = parseInt(keyframeCountInput.value, 10);
  }

  function applyAllFramesMode() {
    state.keyframeCountAuto = allFramesCheckbox.checked;
    keyframeCountField.classList.toggle("hidden", allFramesCheckbox.checked);
    keyframeCountInput.disabled = allFramesCheckbox.checked;
    if (allFramesCheckbox.checked) {
      keyframeCountInput.value = maxKeyframesForBudget(totalRangeFrames(), "output");
      state.lastKeyframeCount = parseInt(keyframeCountInput.value, 10);
    }
  }

  allFramesCheckbox.addEventListener("change", () => {
    applyAllFramesMode();
    extractFrames();
  });

  function onRangeChanged({ follow = null } = {}) {
    startValue.textContent = startSlider.value;
    endValue.textContent = endSlider.value;
    updateRangeInfo();
    if (follow === "start" || follow === "end") {
      setCurrentFrame(parseInt(follow === "start" ? startSlider.value : endSlider.value, 10));
    } else {
      updateTimelineUI();
    }
  }

  startSlider.addEventListener("input", () => {
    stopPlayback();
    if (parseInt(startSlider.value, 10) > parseInt(endSlider.value, 10)) endSlider.value = startSlider.value;
    onRangeChanged({ follow: "start" });
  });
  endSlider.addEventListener("input", () => {
    stopPlayback();
    if (parseInt(endSlider.value, 10) < parseInt(startSlider.value, 10)) startSlider.value = endSlider.value;
    onRangeChanged({ follow: "end" });
  });

  // --- chroma key (cuentagotas sobre el monitor) ---
  frameCanvas.addEventListener("click", (e) => {
    if (!frameCanvas.width) return;
    const rect = frameCanvas.getBoundingClientRect();
    const scaleX = frameCanvas.width / rect.width;
    const scaleY = frameCanvas.height / rect.height;
    const x = Math.max(0, Math.min(frameCanvas.width - 1, Math.floor((e.clientX - rect.left) * scaleX)));
    const y = Math.max(0, Math.min(frameCanvas.height - 1, Math.floor((e.clientY - rect.top) * scaleY)));
    const pixel = frameCtx.getImageData(x, y, 1, 1).data;
    setChromaColor(pixel[0], pixel[1], pixel[2]);
  });

  function setChromaColor(r, g, b) {
    state.chroma = { r, g, b };
    chromaSwatch.style.backgroundColor = `rgb(${r}, ${g}, ${b})`;
    chromaValue.textContent = `rgb(${r}, ${g}, ${b})`;
    debouncedSinglePreview();
  }

  // --- vista previa en vivo del frame actual (paso 3) ---
  const debouncedSinglePreview = debounce(updateSinglePreview, 200);
  let singlePreviewAbort = null;

  async function updateSinglePreview() {
    if (!state.sessionId) return;
    if (singlePreviewAbort) {
      singlePreviewAbort.abort();
    }
    const ac = new AbortController();
    singlePreviewAbort = ac;

    const frame = state.currentFrame;
    singlePreviewFrame.textContent = frame;
    // reverse: si no, la "vista previa del frame actual" mostraría el
    // ÚLTIMO frame del vídeo en vez del actual.
    const params = gatherParams({ start: frame, end: frame, keyframe_count: 1, excluded: [], align_center: false, reverse: false });
    try {
      const res = await fetch(`/api/sessions/${state.sessionId}/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(params),
        signal: ac.signal,
      });
      if (!res.ok) return;
      const data = await res.json();
      if (!data.images.length || ac.signal.aborted) return;
      const img = new Image();
      img.onload = () => {
        if (ac.signal.aborted) return;
        singlePreviewCtx.clearRect(0, 0, singlePreviewCanvas.width, singlePreviewCanvas.height);
        singlePreviewCtx.drawImage(img, 0, 0, singlePreviewCanvas.width, singlePreviewCanvas.height);
      };
      img.src = data.images[0];
    } catch (e) {
      if (e.name !== "AbortError") {
        /* silencioso: es solo una previsualización en vivo */
      }
    }
  }

  toleranceSlider.addEventListener("input", () => {
    toleranceValue.textContent = toleranceSlider.value;
    debouncedSinglePreview();
  });
  featherSlider.addEventListener("input", () => {
    featherValue.textContent = featherSlider.value;
    debouncedSinglePreview();
  });
  sizeSelect.addEventListener("change", () => {
    updateRangeInfo();
    if (currentStep === 4) extractFrames();
    debouncedSinglePreview();
  });
  pixelArtCheckbox.addEventListener("change", () => {
    applyPreviewSmoothing();
    debouncedSinglePreview();
  });

  function applyPreviewSmoothing() {
    const smooth = !pixelArtCheckbox.checked;
    [singlePreviewCtx, step4AnimCtx, animCtx].forEach((ctx) => (ctx.imageSmoothingEnabled = smooth));
    document.body.classList.toggle("pixel-art", !smooth);
  }
  applyPreviewSmoothing();

  alignCenterCheckbox.addEventListener("change", () => {
    try {
      localStorage.setItem("spriteExtractor.alignCenter", alignCenterCheckbox.checked ? "1" : "0");
    } catch (e) {
      /* sin almacenamiento */
    }
    if (currentStep === 4) extractFrames();
  });
  try {
    alignCenterCheckbox.checked = localStorage.getItem("spriteExtractor.alignCenter") === "1";
  } catch (e) {
    /* sin almacenamiento */
  }

  stabilizeSelect.addEventListener("change", () => {
    try {
      localStorage.setItem("spriteExtractor.stabilize", stabilizeSelect.value);
    } catch (e) {
      /* sin almacenamiento */
    }
    if (currentStep === 4) extractFrames();
  });
  try {
    const saved = localStorage.getItem("spriteExtractor.stabilize");
    if (saved && stabilizeSelect.querySelector(`option[value="${saved}"]`)) stabilizeSelect.value = saved;
  } catch (e) {
    /* sin almacenamiento */
  }

  marginSlider.addEventListener("input", () => {
    marginValue.textContent = marginSlider.value;
    saveCropPrefs();
    debouncedSinglePreview();
  });

  // --- recorte manual: rectángulo dibujado sobre el vídeo ---
  // La clave lleva el id de sesión: el recorte se recuerda por vídeo (el
  // rectángulo es en píxeles del vídeo; reutilizarlo en otro vídeo de otra
  // resolución o encuadre recortaría al personaje sin avisar).
  const cropStorageKey = () => `spriteExtractor.fixedCrop.${state.sessionId}`;

  function cropRect() {
    const v = (k) => parseInt(cropInputs[k].value, 10);
    const r = { x: v("x") || 0, y: v("y") || 0, w: v("w") || 0, h: v("h") || 0 };
    return r.w > 0 && r.h > 0 ? r : null;
  }

  function setCropRect(r) {
    cropInputs.x.value = Math.round(r.x);
    cropInputs.y.value = Math.round(r.y);
    cropInputs.w.value = Math.max(1, Math.round(r.w));
    cropInputs.h.value = Math.max(1, Math.round(r.h));
  }

  function saveCropPrefs() {
    try {
      localStorage.setItem(
        cropStorageKey(),
        JSON.stringify({ rect: cropRect(), margin: marginSlider.value })
      );
    } catch (e) {
      /* sin almacenamiento */
    }
  }

  // legacy: recortes guardados por la versión anterior (clave global, sin
  // id de sesión) -> se migran a la clave por sesión en el primer uso.
  const LEGACY_CROP_KEY = "spriteExtractor.fixedCrop";

  function migrateLegacyCropPrefs() {
    try {
      if (state.sessionId && localStorage.getItem(LEGACY_CROP_KEY) !== null &&
          localStorage.getItem(cropStorageKey()) === null) {
        localStorage.setItem(cropStorageKey(), localStorage.getItem(LEGACY_CROP_KEY));
      }
    } catch (e) {
      /* sin almacenamiento */
    }
  }

  function loadCropPrefs() {
    migrateLegacyCropPrefs();
    try {
      const prefs = JSON.parse(localStorage.getItem(cropStorageKey()) || "null");
      if (!prefs) return;
      if (prefs.rect && state.meta) {
        if (prefs.rect.x < state.meta.width && prefs.rect.y < state.meta.height) {
          const clampedRect = {
            x: Math.max(0, prefs.rect.x),
            y: Math.max(0, prefs.rect.y),
            w: Math.min(prefs.rect.w, state.meta.width - Math.max(0, prefs.rect.x)),
            h: Math.min(prefs.rect.h, state.meta.height - Math.max(0, prefs.rect.y)),
          };
          setCropRect(clampedRect);
        }
      } else if (prefs.rect) {
        setCropRect(prefs.rect);
      }
      if (prefs.margin !== undefined) {
        marginSlider.value = prefs.margin;
        marginValue.textContent = prefs.margin;
      }
    } catch (e) {
      /* ignorar preferencias corruptas */
    }
  }

  function drawCropEditor() {
    if (!state.sessionId) return;
    const img = getFrameImage(state.currentFrame);
    const draw = () => {
      if (cropCanvas.width !== img.naturalWidth || cropCanvas.height !== img.naturalHeight) {
        cropCanvas.width = img.naturalWidth;
        cropCanvas.height = img.naturalHeight;
      }
      cropCtx.drawImage(img, 0, 0);
      const r = cropRect();
      if (!r) return;
      // oscurece lo que queda fuera del recorte
      cropCtx.fillStyle = "rgba(0, 0, 0, 0.55)";
      cropCtx.beginPath();
      cropCtx.rect(0, 0, cropCanvas.width, cropCanvas.height);
      cropCtx.rect(r.x, r.y, r.w, r.h);
      cropCtx.fill("evenodd");
      cropCtx.strokeStyle = "#ffd400";
      cropCtx.lineWidth = Math.max(1, cropCanvas.width / 300);
      cropCtx.strokeRect(r.x, r.y, r.w, r.h);
    };
    if (img.complete && img.naturalWidth) draw();
    else img.addEventListener("load", draw, { once: true });
  }

  async function fitCropToSubject() {
    if (!state.sessionId) return;
    cropFitBtn.disabled = true;
    cropStatus.textContent = "Buscando el personaje en el rango...";
    try {
      const requestedCount = allFramesCheckbox.checked
        ? totalRangeFrames()
        : parseInt(keyframeCountInput.value, 10) || state.lastKeyframeCount;
      const params = gatherParams(
        { keyframe_count: requestedCount },
        { budget: "process" }
      );
      const res = await postJSON(`/api/sessions/${state.sessionId}/subject-bbox`, params);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        cropStatus.textContent = `Error: ${errorText(err, res)}`;
        return;
      }
      const b = await res.json();
      setCropRect(b);
      cropStatus.textContent =
        "Recorte ajustado al personaje de este vídeo. Para que todas las animaciones salgan iguales, no lo cambies al abrir las demás: lo que sobresalga se cortará.";
      onCropRectChanged();
    } catch (e) {
      cropStatus.textContent = "Error de red al buscar el personaje.";
    } finally {
      cropFitBtn.disabled = false;
    }
  }

  function onCropRectChanged() {
    saveCropPrefs();
    drawCropEditor();
    debouncedSinglePreview();
  }

  Object.values(cropInputs).forEach((input) => input.addEventListener("change", onCropRectChanged));
  cropFitBtn.addEventListener("click", fitCropToSubject);
  cropFullBtn.addEventListener("click", () => {
    if (!state.meta) return;
    setCropRect({ x: 0, y: 0, w: state.meta.width, h: state.meta.height });
    cropStatus.textContent = `Recorte = fotograma completo (${state.meta.width}x${state.meta.height}).`;
    onCropRectChanged();
  });

  function cropPointFromEvent(e) {
    const rect = cropCanvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(cropCanvas.width, ((e.clientX - rect.left) * cropCanvas.width) / rect.width)),
      y: Math.max(0, Math.min(cropCanvas.height, ((e.clientY - rect.top) * cropCanvas.height) / rect.height)),
    };
  }

  let cropDragStart = null;
  let cropBeforeDrag = null;
  cropCanvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !cropCanvas.width) return;
    e.preventDefault();
    cropDragStart = cropPointFromEvent(e);
    cropBeforeDrag = cropRect();
    try { cropCanvas.setPointerCapture(e.pointerId); } catch (_) {}
  });
  cropCanvas.addEventListener("pointermove", (e) => {
    if (!cropDragStart) return;
    const p = cropPointFromEvent(e);
    setCropRect({
      x: Math.min(cropDragStart.x, p.x),
      y: Math.min(cropDragStart.y, p.y),
      w: Math.abs(p.x - cropDragStart.x),
      h: Math.abs(p.y - cropDragStart.y),
    });
    drawCropEditor();
  });
  const stopCropDrag = (e) => {
    if (!cropDragStart) return;
    try { cropCanvas.releasePointerCapture(e.pointerId); } catch (_) {}
    cropDragStart = null;
    const r = cropRect();
    if (!r || r.w < 8 || r.h < 8) {
      if (cropBeforeDrag) setCropRect(cropBeforeDrag);
      cropStatus.textContent = "Arrastra para dibujar el recorte (un clic no lo cambia).";
      drawCropEditor();
      return;
    }
    onCropRectChanged();
  };
  cropCanvas.addEventListener("pointerup", stopCropDrag);
  cropCanvas.addEventListener("pointercancel", stopCropDrag);

  // --- paso 4: extracción con previsualización de cada frame ---
  async function extractFrames() {
    if (!state.sessionId) return;
    extractStatus.textContent = "Extrayendo y procesando frames...";
    toStep5Btn.disabled = true;
    reextractBtn.disabled = true;
    try {
      const params = gatherParams({ render_excluded: true, frame_offsets: {} });
      const res = await postJSON(`/api/sessions/${state.sessionId}/preview`, params);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        extractStatus.textContent = `Error: ${errorText(err, res)}`;
        return;
      }
      const data = await res.json();
      const candidateSet = new Set(data.keyframes);
      state.excludedFrames = new Set(
        Array.from(state.excludedFrames).filter((idx) => candidateSet.has(idx))
      );
      state.candidateFrames = data.keyframes;
      state.frameSprites = {};
      state.frameImageObjects = {};
      data.keyframes.forEach((idx, i) => {
        state.frameSprites[idx] = data.images[i];
      });
      renderFrameSelector();
      extractStatus.textContent = `${data.keyframes.length} frame(s) procesados.`;
      if (data.clipped && data.clipped.length) {
        extractStatus.textContent +=
          ` En ${data.clipped.length} frame(s) se corta lo que sobresale del recorte (arma, fogonazo...). Es normal si reutilizas el recorte de otra animación; si no lo quieres, amplía el rectángulo en el paso 3.`;
      }
    } catch (e) {
      extractStatus.textContent = "Error de red al extraer los frames.";
    } finally {
      toStep5Btn.disabled = false;
      reextractBtn.disabled = false;
      if (currentStep !== 4) {
        stopStep4Animation();
      }
    }
  }

  function currentThumbSize() {
    return parseInt(thumbSizeSlider.value, 10) || 120;
  }

  function applyOffsetTransform(img, idx, thumbSize = currentThumbSize()) {
    const o = state.frameOffsets[idx];
    const canvasSize = parseInt(sizeSelect.value, 10) || 256;
    if (o && (o.dx || o.dy)) {
      const scale = thumbSize / canvasSize;
      img.style.transform = `translate(${o.dx * scale}px, ${o.dy * scale}px)`;
    } else {
      img.style.transform = "";
    }
  }

  function updateNudgeVisuals(idx, thumbSize = currentThumbSize()) {
    const wrap = frameSelectorGrid.querySelector(`[data-frame-idx="${idx}"]`);
    if (!wrap) return;
    applyOffsetTransform(wrap.querySelector(".frame-thumb img"), idx, thumbSize);
    const readout = wrap.querySelector(".nudge-readout");
    if (readout) {
      const o = state.frameOffsets[idx] || { dx: 0, dy: 0 };
      readout.textContent = `${o.dx >= 0 ? "+" : ""}${o.dx}, ${o.dy >= 0 ? "+" : ""}${o.dy}`;
    }
  }

  function nudgeFrame(idx, dx, dy) {
    const cur = state.frameOffsets[idx] || { dx: 0, dy: 0 };
    const next = { dx: cur.dx + dx, dy: cur.dy + dy };
    if (next.dx === 0 && next.dy === 0) delete state.frameOffsets[idx];
    else state.frameOffsets[idx] = next;
    updateNudgeVisuals(idx);
  }

  function buildNudgeControls(idx) {
    const bar = document.createElement("div");
    bar.className = "nudge-bar";
    const step = 4;

    const makeBtn = (label, dx, dy, title) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nudge-btn";
      btn.textContent = label;
      btn.title = title;
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        nudgeFrame(idx, dx, dy);
      });
      return btn;
    };

    bar.appendChild(makeBtn("◀", -step, 0, "Mover a la izquierda"));
    bar.appendChild(makeBtn("▲", 0, -step, "Mover arriba"));
    bar.appendChild(makeBtn("▼", 0, step, "Mover abajo"));
    bar.appendChild(makeBtn("▶", step, 0, "Mover a la derecha"));

    const resetBtn = document.createElement("button");
    resetBtn.type = "button";
    resetBtn.className = "nudge-btn nudge-reset";
    resetBtn.textContent = "⟲";
    resetBtn.title = "Restablecer posición";
    resetBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      delete state.frameOffsets[idx];
      updateNudgeVisuals(idx);
    });
    bar.appendChild(resetBtn);

    const readout = document.createElement("span");
    readout.className = "nudge-readout";
    readout.textContent = "+0, +0";
    bar.appendChild(readout);

    return bar;
  }

  function renderFrameSelector() {
    const size = currentThumbSize();
    frameSelectorGrid.innerHTML = "";
    state.candidateFrames.forEach((idx) => {
      const excluded = state.excludedFrames.has(idx);

      const wrap = document.createElement("div");
      wrap.className = "frame-thumb-wrap";
      wrap.dataset.frameIdx = idx;

      const thumb = document.createElement("div");
      thumb.className = "frame-thumb" + (excluded ? " excluded" : "");
      thumb.style.width = `${size}px`;
      thumb.style.height = `${size}px`;
      thumb.title = excluded
        ? `Frame ${idx} — excluido (clic para recuperar)`
        : `Frame ${idx} — clic para quitar`;

      const img = document.createElement("img");
      img.src = state.frameSprites[idx];
      img.alt = `frame ${idx}`;
      applyOffsetTransform(img, idx, size);
      thumb.appendChild(img);

      const label = document.createElement("span");
      label.className = "frame-idx";
      label.textContent = idx;
      thumb.appendChild(label);

      const removeBadge = document.createElement("span");
      removeBadge.className = "frame-remove";
      thumb.appendChild(removeBadge);

      thumb.addEventListener("click", () => toggleFrameExcluded(idx));
      wrap.appendChild(thumb);
      wrap.appendChild(buildNudgeControls(idx));
      updateNudgeVisuals(idx, size);

      frameSelectorGrid.appendChild(wrap);
    });
    updateFrameSelectorInfo();
    refreshStep4Animation();
  }

  function updateFrameSelectorInfo() {
    const total = state.candidateFrames.length;
    const kept = effectiveFrameCount();
    const excluded = total - kept;
    frameSelectorInfo.textContent =
      excluded > 0
        ? `${kept} de ${total} frame(s) se usarán en el sprite (${excluded} excluido(s) a mano: clic sobre una miniatura la excluye/recupera).`
        : `${kept} de ${total} frame(s) se usarán en el sprite.`;
    restoreExcludedBtn.classList.toggle("hidden", excluded === 0);
  }

  const debouncedReextractIfCentered = debounce(() => {
    if (alignCenterCheckbox.checked) extractFrames();
  }, 400);

  function toggleFrameExcluded(idx) {
    if (state.excludedFrames.has(idx)) state.excludedFrames.delete(idx);
    else state.excludedFrames.add(idx);
    renderFrameSelector();
    debouncedReextractIfCentered();
  }

  // --- animación en vivo de los sprites del paso 4 ---
  let step4AnimTimer = null;
  let step4AnimFrameIdx = 0;
  let step4AnimFrames = [];

  function stopStep4Animation() {
    if (step4AnimTimer) {
      clearInterval(step4AnimTimer);
      step4AnimTimer = null;
    }
  }

  function frameImageObject(idx) {
    let img = state.frameImageObjects[idx];
    if (!img) {
      img = new Image();
      img.src = state.frameSprites[idx];
      state.frameImageObjects[idx] = img;
    }
    return img;
  }

  function drawStep4AnimFrame() {
    if (!step4AnimFrames.length) return;
    const idx = step4AnimFrames[step4AnimFrameIdx % step4AnimFrames.length];
    step4AnimFrameIdx++;
    const img = frameImageObject(idx);
    if (!img.complete || !img.naturalWidth) return;
    const canvasSize = parseInt(sizeSelect.value, 10) || 256;
    const scale = step4AnimCanvas.width / canvasSize;
    const o = state.frameOffsets[idx] || { dx: 0, dy: 0 };
    step4AnimCtx.clearRect(0, 0, step4AnimCanvas.width, step4AnimCanvas.height);
    step4AnimCtx.drawImage(img, o.dx * scale, o.dy * scale, step4AnimCanvas.width, step4AnimCanvas.height);
  }

  function refreshStep4Animation() {
    step4AnimFrames = state.candidateFrames.filter((idx) => !state.excludedFrames.has(idx));
    step4AnimFrameIdx = 0;
    stopStep4Animation();
    step4AnimCtx.clearRect(0, 0, step4AnimCanvas.width, step4AnimCanvas.height);
    if (!step4AnimFrames.length) {
      step4AnimStatus.textContent = "No hay frames para animar.";
      return;
    }
    const fps = parseInt(step4AnimFpsSlider.value, 10) || 12;
    drawStep4AnimFrame();
    step4AnimTimer = setInterval(drawStep4AnimFrame, 1000 / fps);
    step4AnimStatus.textContent = `${step4AnimFrames.length} frame(s) en bucle.`;
  }

  step4AnimFpsSlider.addEventListener("input", () => {
    step4AnimFpsValue.textContent = step4AnimFpsSlider.value;
    if (step4AnimTimer) {
      clearInterval(step4AnimTimer);
      const fps = parseInt(step4AnimFpsSlider.value, 10) || 12;
      step4AnimTimer = setInterval(drawStep4AnimFrame, 1000 / fps);
    }
  });

  restoreExcludedBtn.addEventListener("click", () => {
    state.excludedFrames.clear();
    renderFrameSelector();
    debouncedReextractIfCentered();
  });

  thumbSizeSlider.addEventListener("input", () => {
    thumbSizeValue.textContent = thumbSizeSlider.value;
    const size = parseInt(thumbSizeSlider.value, 10);
    frameSelectorGrid.querySelectorAll(".frame-thumb").forEach((el) => {
      el.style.width = `${size}px`;
      el.style.height = `${size}px`;
    });
    state.candidateFrames.forEach((idx) => updateNudgeVisuals(idx, size));
  });

  keyframeCountInput.addEventListener("change", () => {
    const n = maxKeyframesForBudget(totalRangeFrames(), "output");
    const previewN = maxKeyframesForBudget(totalRangeFrames(), "preview");
    const parsed = parseInt(keyframeCountInput.value, 10);
    const v = parsed > 0 ? parsed : state.lastKeyframeCount;
    keyframeCountInput.value = Math.max(1, Math.min(v, n));
    state.lastKeyframeCount = parseInt(keyframeCountInput.value, 10);
    const clampNote =
      parsed > n
        ? ` Pediste ${parsed}, pero el máximo permitido es ${n} frame(s): se ha limitado a ${n}.`
        : parsed > previewN
          ? ` La previsualización se limita a ${previewN} frame(s); la generación final puede usar ${state.lastKeyframeCount}.`
          : "";
    extractFrames().then(() => {
      if (clampNote) extractStatus.textContent += clampNote;
    });
  });

  reextractBtn.addEventListener("click", extractFrames);

  // --- cuadrícula de salida ---
  function suggestGrid(count) {
    const cols = Math.max(1, Math.ceil(Math.sqrt(count)));
    const rows = Math.max(1, Math.ceil(count / cols));
    rowsInput.value = rows;
    colsInput.value = cols;
  }

  document.querySelectorAll('input[name="output-mode"]').forEach((r) =>
    r.addEventListener("change", () => {
      gridFields.style.display = outputMode() === "spritesheet" ? "" : "none";
    })
  );

  // --- paso 5: previsualización completa (cuadrícula + animación) ---
  previewBtn.addEventListener("click", async () => {
    if (!state.sessionId) return;
    previewBtn.disabled = true;
    previewStatus.textContent = "Procesando...";
    previewResult.classList.remove("hidden");
    stopAnimation();
    try {
      const res = await postJSON(`/api/sessions/${state.sessionId}/preview`, gatherParams());
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        previewStatus.textContent = `Error: ${errorText(err, res)}`;
        return;
      }
      const data = await res.json();
      state.previewImageObjects = await loadImages(data.images);
      renderSpriteGrid(data.images);
      startAnimation(state.previewImageObjects);
      previewStatus.textContent = `${data.images.length} sprite(s) generados.`;
      if (data.clipped && data.clipped.length) {
        previewStatus.textContent += ` ⚠ ${data.clipped.length} frame(s) no caben enteros en el recorte.`;
      }
    } catch (e) {
      previewStatus.textContent = e.message || "Error de red al generar la previsualización.";
    } finally {
      previewBtn.disabled = false;
    }
  });

  function loadImages(srcs) {
    return Promise.all(
      srcs.map(
        (src) =>
          new Promise((resolve, reject) => {
            const img = new Image();
            img.onload = () => resolve(img);
            img.onerror = () => reject(new Error("Error al cargar la imagen del sprite"));
            img.src = src;
          })
      )
    );
  }

  function renderSpriteGrid(images) {
    spriteGrid.innerHTML = "";
    images.forEach((src, i) => {
      const img = document.createElement("img");
      img.src = src;
      img.alt = `sprite ${i}`;
      img.title = `sprite ${i}`;
      spriteGrid.appendChild(img);
    });
  }

  let animTimer = null;
  let animFrameIdx = 0;

  function startAnimation(images) {
    stopAnimation();
    if (!images.length) return;
    animFrameIdx = 0;
    const fps = parseInt(animFpsSlider.value, 10) || 12;
    drawAnimFrame(images);
    animTimer = setInterval(() => drawAnimFrame(images), 1000 / fps);
  }

  function stopAnimation() {
    if (animTimer) {
      clearInterval(animTimer);
      animTimer = null;
    }
  }

  function drawAnimFrame(images) {
    if (!images.length) return;
    const img = images[animFrameIdx % images.length];
    animCtx.clearRect(0, 0, animCanvas.width, animCanvas.height);
    animCtx.drawImage(img, 0, 0, animCanvas.width, animCanvas.height);
    animFrameIdx++;
  }

  animFpsSlider.addEventListener("input", () => {
    animFpsValue.textContent = animFpsSlider.value;
    if (state.previewImageObjects.length) {
      if (animTimer) {
        clearInterval(animTimer);
        const fps = parseInt(animFpsSlider.value, 10) || 12;
        animTimer = setInterval(() => drawAnimFrame(state.previewImageObjects), 1000 / fps);
      }
    }
  });

  // --- generar y descargar ---
  generateBtn.addEventListener("click", async () => {
    if (!state.sessionId) return;
    const originalText = generateBtn.textContent;
    generateBtn.disabled = true;
    generateBtn.textContent = "Generando...";
    previewStatus.textContent = "Generando archivo final...";
    try {
      const res = await postJSON(
        `/api/sessions/${state.sessionId}/generate`,
        gatherParams({}, { budget: "output" })
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        previewStatus.textContent = `Error: ${errorText(err, res)}`;
        return;
      }
      const data = await res.json();
      const fileRes = await fetch(data.download_url);
      if (!fileRes.ok) {
        throw new Error(`Error al descargar el archivo (${fileRes.status} ${fileRes.statusText})`);
      }
      const blob = await fileRes.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = data.filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      previewStatus.textContent = `¡Archivo ${data.filename} generado y descargado con éxito!`;
    } catch (e) {
      previewStatus.textContent = e.message || "Error de red al generar el archivo.";
    } finally {
      generateBtn.disabled = false;
      generateBtn.textContent = originalText;
    }
  });
})();
