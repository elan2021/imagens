const form = document.getElementById("cadastroForm");
const establishmentInput = document.getElementById("establishmentName");
const ownerInput = document.getElementById("ownerName");
const whatsappInput = document.getElementById("whatsapp");
const feedbackEl = document.getElementById("formFeedback");
const submitBtn = document.getElementById("submitBtn");
const btnText = submitBtn.querySelector(".btn-text");
const btnLoader = submitBtn.querySelector(".btn-loader");

function formatWhatsApp(value) {
  const digits = value.replace(/\D/g, "").slice(0, 11);
  if (digits.length <= 2) {
    return digits.length ? `(${digits}` : "";
  }
  if (digits.length <= 6) {
    return `(${digits.slice(0, 2)}) ${digits.slice(2)}`;
  }
  if (digits.length <= 10) {
    return `(${digits.slice(0, 2)}) ${digits.slice(2, 6)}-${digits.slice(6)}`;
  }
  return `(${digits.slice(0, 2)}) ${digits.slice(2, 7)}-${digits.slice(7)}`;
}

function showFeedback(type, message) {
  feedbackEl.className = `feedback ${type}`;
  feedbackEl.textContent = message;
  feedbackEl.hidden = false;
}

function clearFeedback() {
  feedbackEl.hidden = true;
  feedbackEl.textContent = "";
}

function setLoading(isLoading) {
  submitBtn.disabled = isLoading;
  btnLoader.hidden = !isLoading;
  btnText.textContent = isLoading ? "Salvando..." : "Cadastrar estabelecimento";
}

whatsappInput.addEventListener("input", (event) => {
  event.target.value = formatWhatsApp(event.target.value);
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearFeedback();

  const establishmentName = establishmentInput.value.trim();
  const ownerName = ownerInput.value.trim();
  const whatsapp = whatsappInput.value.trim();
  const whatsappDigits = whatsapp.replace(/\D/g, "");

  if (establishmentName.length < 2) {
    showFeedback("error", "Informe o nome do estabelecimento.");
    establishmentInput.focus();
    return;
  }

  if (ownerName.length < 2) {
    showFeedback("error", "Informe o nome do proprietário.");
    ownerInput.focus();
    return;
  }

  if (whatsappDigits.length < 10 || whatsappDigits.length > 11) {
    showFeedback("error", "Informe um WhatsApp válido com DDD (10 ou 11 dígitos).");
    whatsappInput.focus();
    return;
  }

  setLoading(true);

  try {
    const response = await fetch("/api/cadastros", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        establishmentName,
        ownerName,
        whatsapp,
      }),
    });

    const data = await response.json();

    if (!response.ok || !data.ok) {
      showFeedback("error", data.error || "Não foi possível concluir o cadastro.");
      return;
    }

    showFeedback("success", data.message || "Cadastro realizado com sucesso!");
    form.reset();
  } catch (err) {
    showFeedback("error", "Erro de conexão com o servidor. Tente novamente.");
  } finally {
    setLoading(false);
  }
});
