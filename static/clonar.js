const cloneForm = document.getElementById("cloneForm");
const voiceNameInput = document.getElementById("voiceName");
const referenceFileInput = document.getElementById("referenceFile");
const cloneFeedback = document.getElementById("cloneFeedback");
const cloneBtn = document.getElementById("cloneBtn");
const voicesList = document.getElementById("voicesList");

const studioUserLabel = document.getElementById("studioUserLabel");
const studioLogoutBtn = document.getElementById("studioLogoutBtn");

let currentUser = null;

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
  cloneFeedback.className = `feedback ${type}`;
  cloneFeedback.textContent = message;
  cloneFeedback.hidden = false;
}

function setLoading(isLoading) {
  cloneBtn.disabled = isLoading;
  cloneBtn.querySelector(".btn-loader").hidden = !isLoading;
  cloneBtn.querySelector(".btn-text").textContent = isLoading ? "Processando WAV..." : "Salvar voz clonada";
}

function encodeMonoWav(audioBuffer) {
  const sampleRate = audioBuffer.sampleRate;
  const length = audioBuffer.length;
  const channel = audioBuffer.getChannelData(0);

  const wav = new ArrayBuffer(44 + length * 2);
  const view = new DataView(wav);

  const writeStr = (offset, str) => {
    for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, length * 2, true);

  for (let i = 0; i < length; i++) {
    const clamped = Math.max(-1, Math.min(1, channel[i]));
    view.setInt16(44 + i * 2, Math.round(clamped * 32767), true);
  }
  return new Uint8Array(wav);
}

function uint8ToBase64(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

async function loadVoices() {
  try {
    const res = await fetch("/api/voices");
    const voices = await res.json();
    if (!Array.isArray(voices) || voices.length === 0) {
      voicesList.innerHTML = `<p class="empty-voices">Nenhuma voz clonada ainda. Cadastre a primeira acima!</p>`;
      return;
    }

    voicesList.innerHTML = "";
    for (const voice of voices) {
      const item = document.createElement("div");
      item.className = "voice-item";
      item.innerHTML = `
        <div class="voice-item-info">
          <strong>${voice.name}</strong>
          <span>${Number(voice.durationSec || 0).toFixed(1)}s · WAV</span>
        </div>
        <audio controls preload="none" src="/api/voices/${voice.id}/audio" class="voice-item-audio"></audio>
        <button type="button" class="delete-voice-btn" data-id="${voice.id}">Excluir</button>
      `;
      voicesList.appendChild(item);
    }

    voicesList.querySelectorAll(".delete-voice-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        btn.disabled = true;
        await fetch(`/api/voices/${id}`, { method: "DELETE" });
        loadVoices();
      });
    });
  } catch {
    voicesList.innerHTML = `<p class="empty-voices">Erro ao carregar vozes.</p>`;
  }
}

studioLogoutBtn.addEventListener("click", () => {
  sessionStorage.removeItem("masteraudio_user");
  window.location.replace("/login");
});

cloneForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  cloneFeedback.hidden = true;

  const name = voiceNameInput.value.trim();
  const file = referenceFileInput.files[0];

  if (name.length < 2) {
    showFeedback("error", "Informe um nome para a voz.");
    voiceNameInput.focus();
    return;
  }

  if (!file) {
    showFeedback("error", "Selecione um áudio de referência.");
    referenceFileInput.focus();
    return;
  }

  setLoading(true);

  try {
    const ctx = new OfflineAudioContext(1, 1, 24000);
    const decoded = await ctx.decodeAudioData(await file.arrayBuffer());

    if (decoded.duration < 1 || decoded.duration > 30) {
      showFeedback(
        "error",
        `O áudio tem ${decoded.duration.toFixed(1)}s. Envie uma referência entre 1 e 30 segundos.`
      );
      return;
    }

    const resampler = new OfflineAudioContext(1, Math.ceil(decoded.duration * 24000), 24000);
    const src = resampler.createBufferSource();
    src.buffer = decoded;
    src.connect(resampler.destination);
    src.start(0);
    const rendered = await resampler.startRendering();

    const wavBytes = encodeMonoWav(rendered);
    if (wavBytes.byteLength > 10 * 1024 * 1024) {
      showFeedback("error", "O WAV convertido excedeu 10 MB.");
      return;
    }

    const res = await fetch("/api/voices/clone", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cadastroId: currentUser?.id ? Number(currentUser.id) : null,
        name,
        durationSec: decoded.duration,
        wavBase64: uint8ToBase64(wavBytes),
      }),
    });

    const data = await res.json();
    if (!res.ok || !data.ok) {
      showFeedback("error", data.error || "Não foi possível salvar a voz.");
      return;
    }

    showFeedback("success", data.message || "Voz clonada salva!");
    cloneForm.reset();
    loadVoices();
  } catch (err) {
    showFeedback(
      "error",
      err.name === "EncodingError"
        ? "Formato de áudio não suportado. Tente WAV ou MP3."
        : err.message || "Erro ao processar o áudio."
    );
  } finally {
    setLoading(false);
  }
});

initSession();
loadVoices();
