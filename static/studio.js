const SAMPLE_RATE = 44100;
const MUSIC_ATTACK = 1.5;
const MUSIC_RELEASE = 0.65;
const OUTRO_HOLD = 1.5;
const OUTRO_FADE = 0.65;

const tabPaste = document.getElementById("tabPaste");
const tabAi = document.getElementById("tabAi");
const panelPaste = document.getElementById("panelPaste");
const panelAi = document.getElementById("panelAi");

const audioForm = document.getElementById("audioForm");
const narrationText = document.getElementById("narrationText");
const aiPrompt = document.getElementById("aiPrompt");
const aiTone = document.getElementById("aiTone");
const musicFileInput = document.getElementById("musicFile");
const voiceSelect = document.getElementById("voiceSelect");
const entrySecondsInput = document.getElementById("entrySeconds");
const duckDbInput = document.getElementById("duckDb");
const suggestEntryBtn = document.getElementById("suggestEntryBtn");

const studioFeedback = document.getElementById("studioFeedback");
const generateAudioBtn = document.getElementById("generateAudioBtn");
const spotOutput = document.getElementById("spotOutput");
const spotPreview = document.getElementById("spotPreview");
const spotDownload = document.getElementById("spotDownload");

const studioUserLabel = document.getElementById("studioUserLabel");
const studioLogoutBtn = document.getElementById("studioLogoutBtn");

let activeMode = "paste";
let currentUser = null;
let cachedNarration = null;
let outputUrl = null;
const decodedFileCache = new WeakMap();

function initSession() {
  const raw = sessionStorage.getItem("masteraudio_user");
  if (!raw) {
    window.location.replace("/login");
    return;
  }
  try {
    currentUser = JSON.parse(raw);
    studioUserLabel.textContent = currentUser.establishmentName || currentUser.ownerName || "Conta ativa";
  } catch {
    sessionStorage.removeItem("masteraudio_user");
    window.location.replace("/login");
  }
}

function showFeedback(type, message) {
  studioFeedback.className = `feedback ${type}`;
  studioFeedback.textContent = message;
  studioFeedback.hidden = false;
}

function setLoading(isLoading, label = "Gerando áudio...") {
  generateAudioBtn.disabled = isLoading;
  generateAudioBtn.querySelector(".btn-loader").hidden = !isLoading;
  generateAudioBtn.querySelector(".btn-text").textContent = isLoading ? label : "Gerar áudio";
}

function invalidateOutput() {
  spotPreview.pause();
  spotOutput.hidden = true;
}

function switchTab(mode) {
  activeMode = mode;
  const isPaste = mode === "paste";

  tabPaste.classList.toggle("active", isPaste);
  tabPaste.setAttribute("aria-selected", String(isPaste));
  panelPaste.hidden = !isPaste;

  tabAi.classList.toggle("active", !isPaste);
  tabAi.setAttribute("aria-selected", String(!isPaste));
  panelAi.hidden = isPaste;

  studioFeedback.hidden = true;
}

/* ---------- Web Audio Mixing & Ducking (padrão 5.6s e 12 dB) ---------- */

function suggestEntry(music) {
  const rate = music.sampleRate;
  const signal = music.getChannelData(0);
  const hop = Math.round(rate * 0.025);
  const until = Math.min(10, music.duration * 0.58);
  if (until < 1.3) return Math.max(0, Math.round(until * 10) / 10);

  const energies = [];
  for (let at = 0; at < Math.min(signal.length, (until + 0.5) * rate); at += hop) {
    let sum = 0;
    for (let i = at; i < Math.min(at + hop, signal.length); i += 8) sum += signal[i] ** 2;
    energies.push(Math.sqrt(sum / (hop / 8)));
  }

  const peak = Math.max(...energies, 0.0001);
  let best = Math.min(5.6, until);
  let score = -Infinity;
  for (let i = 38; i < Math.min(energies.length - 8, until / 0.025); i++) {
    const point = i * 0.025;
    const rise = Math.max(0, energies[i] - energies[i - 2]) / peak;
    const prior = (energies[i - 3] + energies[i - 4] + energies[i - 5]) / (3 * peak);
    const candidate = rise * 2 - prior * 0.16 - Math.abs(point - 5.6) * 0.045;
    if (candidate > score) {
      best = point;
      score = candidate;
    }
  }
  return Math.round(best * 10) / 10;
}

function musicEnvelope(time, start, end, total, duck) {
  const attack = Math.max(0, start - MUSIC_ATTACK);
  const release = end + MUSIC_RELEASE;
  let gain = 1;

  if (time >= attack && time < start) {
    const progress = (time - attack) / (start - attack);
    const eased = progress * progress * (3 - 2 * progress);
    gain = duck ** eased;
  } else if (time >= start && time <= end) {
    gain = duck;
  } else if (time > end && time < release) {
    gain = duck + ((1 - duck) * (time - end)) / MUSIC_RELEASE;
  }

  return gain * Math.min(1, time / 0.08, Math.max(0, (total - time) / OUTRO_FADE));
}

function peakOf(buffer) {
  let peak = 0.0001;
  for (let channel = 0; channel < buffer.numberOfChannels; channel++) {
    for (const sample of buffer.getChannelData(channel)) {
      peak = Math.max(peak, Math.abs(sample));
    }
  }
  return peak;
}

function spokenLength(voice, peak) {
  const channels = Array.from({ length: voice.numberOfChannels }, (_, index) => voice.getChannelData(index));
  const frame = Math.round(SAMPLE_RATE * 0.02);
  const floor = Math.max(0.0003, peak * 0.006);

  for (let end = voice.length; end > 0; end -= frame) {
    const start = Math.max(0, end - frame);
    const audible = channels.some((channel) => {
      let energy = 0;
      for (let i = start; i < end; i++) energy += channel[i] ** 2;
      return Math.sqrt(energy / (end - start)) >= floor;
    });
    if (audible) return Math.min(voice.length, end + Math.round(SAMPLE_RATE * 0.12));
  }
  throw new Error("A locução está sem áudio audível.");
}

function renderSpot(music, voice, start, reductionDb) {
  const voicePeak = peakOf(voice);
  const voiceLength = spokenLength(voice, voicePeak);
  const end = start + voiceLength / SAMPLE_RATE;
  const total = end + MUSIC_RELEASE + OUTRO_HOLD + OUTRO_FADE;
  const length = Math.ceil(total * SAMPLE_RATE);
  const voiceOffset = Math.round(start * SAMPLE_RATE);

  const mix = [new Float32Array(length), new Float32Array(length)];
  const duck = 10 ** (-reductionDb / 20);
  const musicGain = Math.min(3, 0.75 / peakOf(music));
  const voiceGain = Math.min(6, 0.84 / voicePeak);
  const overlap = Math.min(Math.round(0.11 * SAMPLE_RATE), Math.floor(music.length / 4));
  const loopLength = music.length - overlap;

  let peak = 0.0001;
  for (let channel = 0; channel < 2; channel++) {
    const bed = music.getChannelData(Math.min(channel, music.numberOfChannels - 1));
    const spoken = voice.getChannelData(Math.min(channel, voice.numberOfChannels - 1));

    for (let i = 0; i < length; i++) {
      const phase = i % loopLength;
      let backing = bed[phase];
      if (i >= loopLength && phase < overlap) {
        const position = phase / overlap;
        backing = bed[loopLength + phase] * (1 - position) + backing * position;
      }

      const voiceIndex = i - voiceOffset;
      const speech =
        voiceIndex >= 0 && voiceIndex < voiceLength
          ? spoken[voiceIndex] * voiceGain * Math.min(1, voiceIndex / 220, (voiceLength - voiceIndex) / 220)
          : 0;

      const value = backing * musicGain * musicEnvelope(i / SAMPLE_RATE, start, end, total, duck) + speech;
      mix[channel][i] = value;
      peak = Math.max(peak, Math.abs(value));
    }
  }

  const wav = new ArrayBuffer(44 + length * 4);
  const header = new DataView(wav);
  for (const [offset, value] of [
    [0, "RIFF"],
    [8, "WAVE"],
    [12, "fmt "],
    [36, "data"],
  ]) {
    for (let i = 0; i < value.length; i++) header.setUint8(offset + i, value.charCodeAt(i));
  }
  header.setUint32(4, wav.byteLength - 8, true);
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 2, true);
  header.setUint32(24, SAMPLE_RATE, true);
  header.setUint32(28, SAMPLE_RATE * 4, true);
  header.setUint16(32, 4, true);
  header.setUint16(34, 16, true);
  header.setUint32(40, length * 4, true);

  const scale = Math.min(1, 0.96 / peak) * 32767;
  for (let i = 0; i < length; i++) {
    header.setInt16(44 + i * 4, Math.round(mix[0][i] * scale), true);
    header.setInt16(46 + i * 4, Math.round(mix[1][i] * scale), true);
  }
  return wav;
}

async function decodeMusicFile(file) {
  if (!file || file.size > 40 * 1024 * 1024) {
    throw new Error("Selecione um áudio de fundo de até 40 MB.");
  }
  if (!decodedFileCache.has(file)) {
    const context = new OfflineAudioContext(2, 1, SAMPLE_RATE);
    const audio = await context.decodeAudioData(await file.arrayBuffer());
    if (audio.duration < 0.15 || audio.duration > 600) {
      throw new Error("Use um áudio de fundo entre 0,15 segundo e 10 minutos.");
    }
    decodedFileCache.set(file, audio);
  }
  return decodedFileCache.get(file);
}

/* ---------- Vozes Clonadas + Modal GPU API ---------- */

async function readJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Erro na requisição.");
  return data;
}

async function loadVoices() {
  try {
    const voices = await readJson("/api/voices");
    voiceSelect.innerHTML = "";
    voiceSelect.add(new Option(voices.length ? "Selecione uma voz clonada..." : "Nenhuma voz clonada ainda", ""));
    for (const voice of voices) {
      voiceSelect.add(new Option(`${voice.name} (${Number(voice.durationSec || 0).toFixed(1)}s)`, voice.id));
    }
    if (!voices.length) {
      showFeedback("error", 'Nenhuma voz clonada encontrada. Clique em "+ Clonar voz" para cadastrar uma.');
    }
  } catch (err) {
    voiceSelect.innerHTML = "";
    voiceSelect.add(new Option("Erro ao carregar vozes", ""));
    showFeedback("error", err.message);
  }
}

async function generateVoiceWav(voiceId, text) {
  const sig = JSON.stringify([voiceId, text]);
  if (cachedNarration?.sig === sig) return cachedNarration;

  setLoading(true, "Gerando locução na GPU do Modal...");
  const response = await fetch("/api/modal/synthesize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      voiceId,
      text,
      exaggeration: 0.5,
      cfgWeight: 0.5,
    }),
  });

  if (!response.ok) {
    let errMsg = "Falha ao gerar áudio na GPU do Modal.";
    try {
      const errData = await response.json();
      if (errData.error) errMsg = errData.error;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(errMsg);
  }

  const arrayBuffer = await response.arrayBuffer();
  const buffer = await new OfflineAudioContext(2, 1, SAMPLE_RATE).decodeAudioData(arrayBuffer.slice(0));
  cachedNarration = { sig, buffer, arrayBuffer };
  return cachedNarration;
}

/* ---------- Events ---------- */

tabPaste.addEventListener("click", () => switchTab("paste"));
tabAi.addEventListener("click", () => switchTab("ai"));

musicFileInput.addEventListener("change", () => {
  suggestEntryBtn.disabled = !musicFileInput.files[0];
  invalidateOutput();
});

voiceSelect.addEventListener("change", () => {
  cachedNarration = null;
  invalidateOutput();
});

narrationText.addEventListener("input", () => {
  cachedNarration = null;
  invalidateOutput();
});

entrySecondsInput.addEventListener("input", invalidateOutput);
duckDbInput.addEventListener("input", invalidateOutput);

suggestEntryBtn.addEventListener("click", async () => {
  const file = musicFileInput.files[0];
  if (!file) return;
  studioFeedback.hidden = true;
  suggestEntryBtn.disabled = true;
  try {
    const music = await decodeMusicFile(file);
    const suggested = suggestEntry(music);
    entrySecondsInput.value = suggested;
    invalidateOutput();
    showFeedback("success", `Entrada sugerida em ${String(suggested).replace(".", ",")} s.`);
  } catch (err) {
    showFeedback("error", err.message);
  } finally {
    suggestEntryBtn.disabled = !musicFileInput.files[0];
  }
});

studioLogoutBtn.addEventListener("click", () => {
  sessionStorage.removeItem("masteraudio_user");
  window.location.replace("/login");
});

audioForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  studioFeedback.hidden = true;
  invalidateOutput();

  const text =
    activeMode === "paste"
      ? narrationText.value.trim()
      : aiPrompt.value.trim();

  if (text.length < 5) {
    showFeedback(
      "error",
      activeMode === "paste"
        ? "Cole o texto da narração (mínimo de 5 caracteres)."
        : "Descreva o que deseja gerar com IA."
    );
    (activeMode === "paste" ? narrationText : aiPrompt).focus();
    return;
  }

  if (!voiceSelect.value) {
    showFeedback("error", "Escolha uma voz do Qwen3 TTS.");
    voiceSelect.focus();
    return;
  }

  if (!entrySecondsInput.checkValidity() || !duckDbInput.checkValidity()) {
    showFeedback("error", "Informe uma entrada entre 0 e 30 s e redução entre 6 e 36 dB.");
    return;
  }

  setLoading(true, "Preparando...");

  try {
    const musicFile = musicFileInput.files[0];
    const musicBuffer = musicFile ? await decodeMusicFile(musicFile) : null;

    const narration = await generateVoiceWav(voiceSelect.value, text);
    if (narration.buffer.duration > 180) {
      throw new Error("Use uma locução de até 3 minutos.");
    }

    let finalBlob;
    if (musicBuffer) {
      setLoading(true, "Mixando música e locução...");
      const wavBuffer = renderSpot(
        musicBuffer,
        narration.buffer,
        Number(entrySecondsInput.value),
        Number(duckDbInput.value)
      );
      finalBlob = new Blob([wavBuffer], { type: "audio/wav" });
    } else {
      finalBlob = new Blob([narration.arrayBuffer], { type: "audio/wav" });
    }

    if (outputUrl) URL.revokeObjectURL(outputUrl);
    outputUrl = URL.createObjectURL(finalBlob);
    spotPreview.src = outputUrl;
    spotDownload.href = outputUrl;
    spotOutput.hidden = false;

    const selectedVoiceName = voiceSelect.options[voiceSelect.selectedIndex]?.text || voiceSelect.value;
    fetch("/api/audio/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cadastroId: currentUser?.id ? Number(currentUser.id) : null,
        mode: activeMode,
        narration: text,
        background: musicFile ? musicFile.name : "Sem fundo",
        voice: selectedVoiceName,
      }),
    }).catch(() => {});

    showFeedback(
      "success",
      musicBuffer
        ? "Spot mixado com sucesso! Ouça abaixo ou baixe o WAV."
        : "Locução gerada sem música de fundo. Ouça abaixo ou baixe o WAV."
    );
  } catch (err) {
    showFeedback(
      "error",
      err.name === "EncodingError"
        ? "Não consegui abrir esse formato de áudio. Tente MP3 ou WAV."
        : err.message || "Erro ao gerar o áudio."
    );
  } finally {
    setLoading(false);
  }
});

initSession();
loadVoices();
