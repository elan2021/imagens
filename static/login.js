const requestOtpForm = document.getElementById("requestOtpForm");
const verifyOtpForm = document.getElementById("verifyOtpForm");
const loggedInView = document.getElementById("loggedInView");
const loginSubtitle = document.getElementById("loginSubtitle");

const loginWhatsappInput = document.getElementById("loginWhatsapp");
const otpCodeInput = document.getElementById("otpCode");
const testCodeValue = document.getElementById("testCodeValue");

const requestFeedback = document.getElementById("requestFeedback");
const verifyFeedback = document.getElementById("verifyFeedback");
const welcomeSummary = document.getElementById("welcomeSummary");

const sendOtpBtn = document.getElementById("sendOtpBtn");
const verifyOtpBtn = document.getElementById("verifyOtpBtn");
const changeWhatsappBtn = document.getElementById("changeWhatsappBtn");
const logoutBtn = document.getElementById("logoutBtn");

let currentWhatsapp = "";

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

function showFeedback(el, type, message) {
  el.className = `feedback ${type}`;
  el.textContent = message;
  el.hidden = false;
}

function clearFeedback(el) {
  el.hidden = true;
  el.textContent = "";
}

function setButtonLoading(btn, isLoading, defaultLabel, loadingLabel) {
  btn.disabled = isLoading;
  btn.querySelector(".btn-loader").hidden = !isLoading;
  btn.querySelector(".btn-text").textContent = isLoading ? loadingLabel : defaultLabel;
}

function showAuthenticatedUser(user) {
  requestOtpForm.hidden = true;
  verifyOtpForm.hidden = true;
  loggedInView.hidden = false;
  loginSubtitle.textContent = "Sessão ativa na Master Audio.";
  welcomeSummary.textContent = `Bem-vindo, ${user.ownerName}! Estabelecimento "${user.establishmentName}" conectado.`;
}

loginWhatsappInput.addEventListener("input", (event) => {
  event.target.value = formatWhatsApp(event.target.value);
});

otpCodeInput.addEventListener("input", (event) => {
  event.target.value = event.target.value.replace(/\D/g, "").slice(0, 6);
});

requestOtpForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearFeedback(requestFeedback);

  const whatsapp = loginWhatsappInput.value.trim();
  const digits = whatsapp.replace(/\D/g, "");

  if (digits.length < 10 || digits.length > 11) {
    showFeedback(requestFeedback, "error", "Informe um WhatsApp válido com DDD.");
    loginWhatsappInput.focus();
    return;
  }

  setButtonLoading(sendOtpBtn, true, "Enviar código OTP", "Enviando...");

  try {
    const response = await fetch("/api/auth/request-otp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ whatsapp }),
    });
    const data = await response.json();

    if (!response.ok || !data.ok) {
      showFeedback(requestFeedback, "error", data.error || "Não foi possível enviar o código.");
      return;
    }

    currentWhatsapp = whatsapp;
    testCodeValue.textContent = data.testCode || "123456";
    requestOtpForm.hidden = true;
    verifyOtpForm.hidden = false;
    loginSubtitle.textContent = `Digite o código enviado para ${whatsapp}.`;
    otpCodeInput.value = "";
    otpCodeInput.focus();
  } catch (err) {
    showFeedback(requestFeedback, "error", "Erro de conexão com o servidor.");
  } finally {
    setButtonLoading(sendOtpBtn, false, "Enviar código OTP", "Enviando...");
  }
});

verifyOtpForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearFeedback(verifyFeedback);

  const code = otpCodeInput.value.replace(/\D/g, "");
  if (code.length !== 6) {
    showFeedback(verifyFeedback, "error", "Digite os 6 dígitos do código OTP.");
    otpCodeInput.focus();
    return;
  }

  setButtonLoading(verifyOtpBtn, true, "Validar e entrar", "Validando...");

  try {
    const response = await fetch("/api/auth/verify-otp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        whatsapp: currentWhatsapp,
        code,
      }),
    });
    const data = await response.json();

    if (!response.ok || !data.ok) {
      showFeedback(verifyFeedback, "error", data.error || "Código inválido.");
      return;
    }

    sessionStorage.setItem("masteraudio_user", JSON.stringify(data.user));
    window.location.href = "/studio";
  } catch (err) {
    showFeedback(verifyFeedback, "error", "Erro de conexão com o servidor.");
  } finally {
    setButtonLoading(verifyOtpBtn, false, "Validar e entrar", "Validando...");
  }
});

changeWhatsappBtn.addEventListener("click", () => {
  clearFeedback(verifyFeedback);
  clearFeedback(requestFeedback);
  verifyOtpForm.hidden = true;
  requestOtpForm.hidden = false;
  loginSubtitle.textContent = "Informe o WhatsApp cadastrado para receber seu código de acesso.";
  loginWhatsappInput.focus();
});

logoutBtn.addEventListener("click", () => {
  sessionStorage.removeItem("masteraudio_user");
  loggedInView.hidden = true;
  verifyOtpForm.hidden = true;
  requestOtpForm.hidden = false;
  loginSubtitle.textContent = "Informe o WhatsApp cadastrado para receber seu código de acesso.";
  loginWhatsappInput.value = "";
  otpCodeInput.value = "";
});

const savedUser = sessionStorage.getItem("masteraudio_user");
if (savedUser) {
  try {
    JSON.parse(savedUser);
    window.location.replace("/studio");
  } catch {
    sessionStorage.removeItem("masteraudio_user");
  }
}
