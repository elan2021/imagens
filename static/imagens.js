const createFolderForm = document.getElementById("createFolderForm");
const folderNameInput = document.getElementById("folderNameInput");
const foldersBar = document.getElementById("foldersBar");
const uploadPanel = document.getElementById("uploadPanel");
const emptyFoldersState = document.getElementById("emptyFoldersState");
const activeFolderTitle = document.getElementById("activeFolderTitle");
const activeFolderCount = document.getElementById("activeFolderCount");
const pngFileInput = document.getElementById("pngFileInput");
const deleteFolderBtn = document.getElementById("deleteFolderBtn");
const galleryFeedback = document.getElementById("galleryFeedback");
const imagesGrid = document.getElementById("imagesGrid");

let foldersData = [];
let activeFolderName = null;

function showFeedback(type, message) {
  galleryFeedback.className = `feedback ${type}`;
  galleryFeedback.textContent = message;
  galleryFeedback.hidden = false;
}

function clearFeedback() {
  galleryFeedback.hidden = true;
  galleryFeedback.textContent = "";
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error(`Falha ao ler ${file.name}`));
    reader.readAsDataURL(file);
  });
}

function renderFolders() {
  foldersBar.innerHTML = "";

  if (!foldersData.length) {
    uploadPanel.hidden = true;
    emptyFoldersState.hidden = false;
    return;
  }

  emptyFoldersState.hidden = true;
  if (!activeFolderName || !foldersData.some((f) => f.name === activeFolderName)) {
    activeFolderName = foldersData[0].name;
  }

  for (const folder of foldersData) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `folder-pill${folder.name === activeFolderName ? " active" : ""}`;
    btn.textContent = `${folder.name} (${folder.files.length})`;
    btn.addEventListener("click", () => {
      activeFolderName = folder.name;
      clearFeedback();
      renderFolders();
      renderImages();
    });
    foldersBar.appendChild(btn);
  }

  uploadPanel.hidden = false;
  renderImages();
}

function renderImages() {
  const folder = foldersData.find((f) => f.name === activeFolderName);
  if (!folder) return;

  activeFolderTitle.textContent = `Pasta: ${folder.name}`;
  activeFolderCount.textContent =
    folder.files.length === 1 ? "1 imagem" : `${folder.files.length} imagens`;

  imagesGrid.innerHTML = "";
  if (!folder.files.length) {
    imagesGrid.innerHTML = `<p class="empty-voices">Nenhuma imagem PNG nesta pasta ainda. Clique em "+ Subir PNG(s)" acima.</p>`;
    return;
  }

  for (const file of folder.files) {
    const card = document.createElement("div");
    card.className = "image-card";
    card.innerHTML = `
      <div class="image-checkerboard">
        <img src="${file.path}" alt="${file.filename}" loading="lazy" />
      </div>
      <div class="image-meta">
        <strong class="image-name" title="${file.filename}">${file.filename}</strong>
        <div class="image-url-row">
          <input type="text" class="image-url-input" value="${file.url}" readonly />
          <button type="button" class="copy-url-btn">Copiar</button>
        </div>
        <div class="image-card-actions">
          <a href="${file.path}" target="_blank" rel="noopener" class="inline-link">Abrir imagem</a>
          <button type="button" class="delete-voice-btn" data-file="${file.filename}">Excluir</button>
        </div>
      </div>
    `;

    const copyBtn = card.querySelector(".copy-url-btn");
    const urlInput = card.querySelector(".image-url-input");
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(urlInput.value);
        copyBtn.textContent = "Copiado!";
        setTimeout(() => {
          copyBtn.textContent = "Copiar";
        }, 1500);
      } catch {
        urlInput.select();
        document.execCommand("copy");
      }
    });

    card.querySelector(".delete-voice-btn").addEventListener("click", async () => {
      await fetch(`/api/folders/${encodeURIComponent(folder.name)}/files/${encodeURIComponent(file.filename)}`, {
        method: "DELETE",
      });
      await loadFolders();
    });

    imagesGrid.appendChild(card);
  }
}

async function loadFolders() {
  try {
    const res = await fetch("/api/folders");
    foldersData = await res.json();
    renderFolders();
  } catch {
    showFeedback("error", "Erro ao carregar pastas.");
  }
}

createFolderForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearFeedback();

  const name = folderNameInput.value.trim();
  if (!name) return;

  try {
    const res = await fetch("/api/folders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      showFeedback("error", data.error || "Não foi possível criar a pasta.");
      return;
    }
    folderNameInput.value = "";
    activeFolderName = data.name;
    await loadFolders();
    showFeedback("success", `Pasta "${data.name}" pronta.`);
  } catch {
    showFeedback("error", "Erro de conexão ao criar pasta.");
  }
});

pngFileInput.addEventListener("change", async () => {
  clearFeedback();
  const files = Array.from(pngFileInput.files || []);
  if (!files.length || !activeFolderName) return;

  let uploaded = 0;
  for (const file of files) {
    if (!file.name.toLowerCase().endsWith(".png") && file.type !== "image/png") {
      showFeedback("error", `"${file.name}" não é um arquivo PNG.`);
      continue;
    }
    try {
      const pngBase64 = await fileToBase64(file);
      const res = await fetch(`/api/folders/${encodeURIComponent(activeFolderName)}/upload`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: file.name,
          pngBase64,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        showFeedback("error", data.error || `Erro ao enviar "${file.name}".`);
      } else {
        uploaded += 1;
      }
    } catch (err) {
      showFeedback("error", err.message);
    }
  }

  pngFileInput.value = "";
  await loadFolders();
  if (uploaded > 0) {
    showFeedback("success", `${uploaded} ${uploaded === 1 ? "imagem enviada" : "imagens enviadas"} com sucesso!`);
  }
});

deleteFolderBtn.addEventListener("click", async () => {
  if (!activeFolderName) return;
  const folderToDelete = activeFolderName;
  await fetch(`/api/folders/${encodeURIComponent(folderToDelete)}`, { method: "DELETE" });
  activeFolderName = null;
  clearFeedback();
  await loadFolders();
});

loadFolders();
