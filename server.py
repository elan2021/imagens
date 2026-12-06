import base64
import io
import json
import os
import re
import shutil
import urllib.error
import urllib.request
import uuid
import wave
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
VOICES_DIR = BASE_DIR / "voices"
UPLOADS_DIR = BASE_DIR / "uploads"
TEST_OTP_CODE = os.environ.get("TEST_OTP_CODE", "123456")
QWEN_STUDIO_URL = f"http://127.0.0.1:{os.environ.get('QWEN_STUDIO_PORT', '7860')}"
DEFAULT_MODAL_API_URL = "https://elanbarbosa2017--chatterbox-ptbr-chatterbox-api.us-east.modal.run/synthesize"


def load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_dotenv(BASE_DIR / ".env")


def get_turso_http_url() -> str:
    """Convert libsql:// URL to https://.../v2/pipeline for Turso Hrana HTTP API."""
    raw_url = os.environ.get("TURSO_DATABASE_URL", "").strip().strip('"').strip("'")
    if raw_url.startswith("TURSO_DATABASE_URL="):
        raw_url = raw_url[len("TURSO_DATABASE_URL=") :].strip().strip('"').strip("'")
    if not raw_url:
        raise RuntimeError("TURSO_DATABASE_URL is not configured.")
    if raw_url.startswith("libsql://"):
        base_url = "https://" + raw_url[len("libsql://") :]
    elif raw_url.startswith(("https://", "http://")):
        base_url = raw_url
    elif "://" not in raw_url:
        base_url = "https://" + raw_url
    else:
        raise RuntimeError("Unsupported TURSO_DATABASE_URL scheme.")
    return base_url.rstrip("/") + "/v2/pipeline"


def _turso_arg(value: Any) -> dict[str, Any]:
    """Encode a Python value as a Turso Hrana HTTP argument."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    return {"type": "text", "value": str(value)}


def execute_turso(sql: str, params: list[Any] | None = None) -> dict[str, Any]:
    """Execute a single parameterized SQL statement against Turso via HTTP."""
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TURSO_AUTH_TOKEN is not configured.")

    stmt: dict[str, Any] = {"sql": sql}
    if params:
        stmt["args"] = [_turso_arg(p) for p in params]

    payload = json.dumps(
        {
            "requests": [
                {"type": "execute", "stmt": stmt},
                {"type": "close"},
            ]
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        get_turso_http_url(),
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Turso HTTP error {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Turso connection error: {exc.reason}") from exc

    results = body.get("results", [])
    if not results:
        raise RuntimeError("Empty response from Turso.")

    first = results[0]
    if first.get("type") == "error":
        err = first.get("error", {})
        raise RuntimeError(err.get("message", "Unknown Turso SQL error."))

    return first.get("response", {}).get("result", {})


_schema_ready = False


def ensure_schema() -> None:
    """Create required database tables if they do not already exist."""
    global _schema_ready
    if _schema_ready:
        return
    execute_turso(
        """
        CREATE TABLE IF NOT EXISTS cadastros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            establishment_name TEXT NOT NULL,
            owner_name TEXT NOT NULL,
            whatsapp TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    execute_turso(
        """
        CREATE TABLE IF NOT EXISTS audio_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cadastro_id INTEGER,
            mode TEXT NOT NULL,
            narration_text TEXT NOT NULL,
            background_track TEXT NOT NULL,
            voice TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    execute_turso(
        """
        CREATE TABLE IF NOT EXISTS cloned_voices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cadastro_id INTEGER,
            name TEXT NOT NULL,
            filename TEXT NOT NULL,
            duration_sec REAL NOT NULL DEFAULT 0,
            wav_base64 TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    try:
        execute_turso("ALTER TABLE cloned_voices ADD COLUMN wav_base64 TEXT")
    except Exception:
        pass
    execute_turso(
        """
        CREATE TABLE IF NOT EXISTS image_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    execute_turso(
        """
        CREATE TABLE IF NOT EXISTS uploaded_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_name TEXT NOT NULL,
            filename TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            png_base64 TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(folder_name, filename)
        )
        """
    )
    _schema_ready = True


class AppHandler(SimpleHTTPRequestHandler):
    """Serve static assets and JSON API endpoints."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[server] {self.address_string()} - {format % args}")

    def _send_json(self, status: int, data: dict[str, Any] | list[Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/api/health":
            try:
                execute_turso("SELECT 1")
                self._send_json(HTTPStatus.OK, {"ok": True, "database": "connected"})
            except Exception as exc:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )
            return

        if self.path == "/spots/voices":
            self._handle_qwen_voices()
            return

        job_match = re.fullmatch(r"/spots/voice/([a-f0-9]{32})", self.path)
        if job_match:
            self._handle_qwen_job(job_match.group(1))
            return

        audio_match = re.fullmatch(r"/spots/voice-audio/([a-f0-9]{32}\.wav)", self.path)
        if audio_match:
            self._handle_qwen_audio(audio_match.group(1))
            return

        if self.path == "/api/voices":
            self._handle_list_voices()
            return

        voice_audio_match = re.fullmatch(r"/api/voices/(\d+)/audio", self.path)
        if voice_audio_match:
            self._handle_voice_audio(int(voice_audio_match.group(1)))
            return

        if self.path == "/api/folders":
            self._handle_list_folders()
            return

        upload_match = re.fullmatch(r"/uploads/([a-zA-Z0-9_-]+)/([a-zA-Z0-9_.-]+\.png)", self.path)
        if upload_match:
            self._handle_serve_upload(upload_match.group(1), upload_match.group(2))
            return

        if self.path == "/":
            self.path = "/index.html"
        elif self.path == "/login":
            self.path = "/login.html"
        elif self.path == "/studio":
            self.path = "/studio.html"
        elif self.path == "/clonar":
            self.path = "/clonar.html"
        elif self.path == "/imagens":
            self.path = "/imagens.html"
        super().do_GET()

    def _read_json_body(self, max_bytes: int = 16_384) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Content-Length inválido."})
            return None

        if length <= 0 or length > max_bytes:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Payload inválido ou grande demais."})
            return None

        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "JSON inválido."})
            return None

    def _find_cadastro_by_whatsapp(self, whatsapp_digits: str) -> dict[str, Any] | None:
        ensure_schema()
        result = execute_turso(
            """
            SELECT id, establishment_name, owner_name, whatsapp
            FROM cadastros
            WHERE whatsapp = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            [whatsapp_digits],
        )
        rows = result.get("rows", [])
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row[0].get("value"),
            "establishmentName": row[1].get("value"),
            "ownerName": row[2].get("value"),
            "whatsapp": row[3].get("value"),
        }

    def do_POST(self) -> None:
        if self.path == "/api/cadastros":
            self._handle_create_cadastro()
        elif self.path == "/api/auth/request-otp":
            self._handle_request_otp()
        elif self.path == "/api/auth/verify-otp":
            self._handle_verify_otp()
        elif self.path == "/api/audio/generate":
            self._handle_generate_audio()
        elif self.path == "/spots/voice":
            self._handle_qwen_speak()
        elif self.path == "/api/voices/clone":
            self._handle_clone_voice()
        elif self.path == "/api/modal/synthesize":
            self._handle_modal_synthesize()
        elif self.path == "/api/folders":
            self._handle_create_folder()
        else:
            upload_post = re.fullmatch(r"/api/folders/([a-zA-Z0-9_-]+)/upload", self.path)
            if upload_post:
                self._handle_upload_png(upload_post.group(1))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Rota não encontrada."})

    def do_DELETE(self) -> None:
        match = re.fullmatch(r"/api/voices/(\d+)", self.path)
        if match:
            self._handle_delete_voice(int(match.group(1)))
            return
        file_del = re.fullmatch(r"/api/folders/([a-zA-Z0-9_-]+)/files/([a-zA-Z0-9_.-]+\.png)", self.path)
        if file_del:
            self._handle_delete_upload(file_del.group(1), file_del.group(2))
            return
        folder_del = re.fullmatch(r"/api/folders/([a-zA-Z0-9_-]+)", self.path)
        if folder_del:
            self._handle_delete_folder(folder_del.group(1))
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Rota não encontrada."})

    def _handle_create_cadastro(self) -> None:
        data = self._read_json_body()
        if data is None:
            return

        establishment_name = str(data.get("establishmentName", "")).strip()
        owner_name = str(data.get("ownerName", "")).strip()
        whatsapp_raw = str(data.get("whatsapp", "")).strip()
        whatsapp_digits = re.sub(r"\D", "", whatsapp_raw)

        if len(establishment_name) < 2:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Informe o nome do estabelecimento."},
            )
            return

        if len(owner_name) < 2:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Informe o nome do proprietário."},
            )
            return

        if len(whatsapp_digits) < 10 or len(whatsapp_digits) > 13:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Informe um WhatsApp válido com DDD."},
            )
            return

        try:
            ensure_schema()
            result = execute_turso(
                """
                INSERT INTO cadastros (establishment_name, owner_name, whatsapp)
                VALUES (?, ?, ?)
                """,
                [establishment_name, owner_name, whatsapp_digits],
            )
            last_id = result.get("last_insert_rowid")
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "id": last_id,
                    "message": "Cadastro realizado com sucesso!",
                },
            )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Erro ao salvar no banco: {exc}"},
            )

    def _handle_request_otp(self) -> None:
        data = self._read_json_body()
        if data is None:
            return

        whatsapp_digits = re.sub(r"\D", "", str(data.get("whatsapp", "")))
        if len(whatsapp_digits) < 10 or len(whatsapp_digits) > 13:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Informe um WhatsApp válido com DDD."},
            )
            return

        try:
            user = self._find_cadastro_by_whatsapp(whatsapp_digits)
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Erro ao consultar o banco: {exc}"},
            )
            return

        if user is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"ok": False, "error": "WhatsApp não encontrado. Faça seu cadastro primeiro."},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "message": f"Código OTP gerado para {user['establishmentName']}.",
                "testCode": TEST_OTP_CODE,
            },
        )

    def _handle_verify_otp(self) -> None:
        data = self._read_json_body()
        if data is None:
            return

        whatsapp_digits = re.sub(r"\D", "", str(data.get("whatsapp", "")))
        code = re.sub(r"\D", "", str(data.get("code", "")))

        if len(whatsapp_digits) < 10 or len(whatsapp_digits) > 13:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "WhatsApp inválido."},
            )
            return

        if len(code) != 6:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Digite o código OTP de 6 dígitos."},
            )
            return

        if code != TEST_OTP_CODE:
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {"ok": False, "error": "Código OTP inválido. Use o código de teste."},
            )
            return

        try:
            user = self._find_cadastro_by_whatsapp(whatsapp_digits)
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Erro ao consultar o banco: {exc}"},
            )
            return

        if user is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"ok": False, "error": "WhatsApp não encontrado."},
            )
            return

        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "message": "Login realizado com sucesso!",
                "user": user,
            },
        )

    def _handle_generate_audio(self) -> None:
        data = self._read_json_body()
        if data is None:
            return

        mode = str(data.get("mode", "paste")).strip()
        narration = str(data.get("narration", "")).strip()
        background = str(data.get("background", "")).strip()
        voice = str(data.get("voice", "")).strip()
        cadastro_id = data.get("cadastroId")

        if mode not in ("paste", "ai"):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Modo inválido."})
            return

        if len(narration) < 5:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Informe o texto da narração ou o comando para IA."},
            )
            return

        if not background:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Escolha um fundo musical."})
            return

        if not voice:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Escolha uma voz."})
            return

        try:
            ensure_schema()
            result = execute_turso(
                """
                INSERT INTO audio_requests (cadastro_id, mode, narration_text, background_track, voice)
                VALUES (?, ?, ?, ?, ?)
                """,
                [cadastro_id, mode, narration, background, voice],
            )
            request_id = result.get("last_insert_rowid")
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "id": request_id,
                    "message": f"Áudio #{request_id} enviado para geração com voz \"{voice}\" e fundo \"{background}\".",
                },
            )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Erro ao registrar pedido de áudio: {exc}"},
            )

    def _qwen_request(
        self,
        upstream_path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        timeout: int = 8,
    ) -> tuple[int, bytes, str]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(
            QWEN_STUDIO_URL + upstream_path,
            data=data,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type", "application/json")

    def _handle_qwen_voices(self) -> None:
        try:
            status, body, _ = self._qwen_request("/api/voices")
            data = json.loads(body.decode("utf-8"))
            if status >= 400:
                self._send_json(status, {"error": data.get("error", "O Qwen3 TTS não conseguiu listar as vozes.")})
                return
            voices = [{"id": item.get("id"), "name": item.get("name")} for item in data]
            self._send_json(HTTPStatus.OK, voices)
        except Exception:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Qwen3 TTS indisponível. Confira se o Voz Studio está aberto."},
            )

    def _handle_qwen_speak(self) -> None:
        data = self._read_json_body()
        if data is None:
            return

        text = str(data.get("text", "")).strip()
        voice = str(data.get("voice", "")).strip()
        locale = str(data.get("locale", "pt-BR")).strip()
        preset = str(data.get("preset", "stable")).strip()

        if not text or len(text) > 4000 or not re.fullmatch(r"[a-f0-9]{32}", voice):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Escolha uma voz e informe até 4.000 caracteres."},
            )
            return

        if locale not in ("pt-BR", "es-UY") or preset not in ("stable", "expressive"):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Idioma ou perfil inválido."})
            return

        try:
            status, body, _ = self._qwen_request(
                "/api/encarteiro/speak",
                method="POST",
                payload={"text": text, "voice": voice, "locale": locale, "preset": preset},
            )
            if status == 404:
                if locale != "pt-BR":
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "O Voz Studio padrão gera em português."},
                    )
                    return
                status, body, _ = self._qwen_request(
                    "/api/speak",
                    method="POST",
                    payload={
                        "text": text,
                        "voice": voice,
                        "temperature": 0.82 if preset == "expressive" else 0.65,
                    },
                )

            resp_data = json.loads(body.decode("utf-8"))
            if status >= 400:
                self._send_json(status, {"error": resp_data.get("error", "O Qwen3 TTS não conseguiu gerar a locução.")})
                return
            self._send_json(HTTPStatus.OK, {"job": resp_data.get("job")})
        except Exception:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Qwen3 TTS indisponível. Confira se o Voz Studio está aberto."},
            )

    def _handle_qwen_job(self, job_id: str) -> None:
        try:
            status, body, _ = self._qwen_request(f"/api/jobs/{job_id}")
            resp_data = json.loads(body.decode("utf-8"))
            if status >= 400:
                self._send_json(status, {"error": resp_data.get("error", "O Qwen3 TTS não conseguiu consultar o job.")})
                return

            result = resp_data.get("result") or {}
            raw_url = str(result.get("url") or "")
            file_match = re.fullmatch(r"/outputs/([a-f0-9]{32}\.wav)", raw_url)
            job_status = resp_data.get("status")
            message = resp_data.get("message")
            if job_status == "error" and not re.match(r"^Falha no trecho \d+\.", str(message or "")):
                message = "A tarefa de voz falhou. Confira o log do Voz Studio."

            self._send_json(
                HTTPStatus.OK,
                {
                    "status": job_status,
                    "message": message,
                    "voice": {"id": result.get("id"), "name": result.get("name")} if result.get("id") else None,
                    "audio": f"/spots/voice-audio/{file_match.group(1)}" if file_match else None,
                },
            )
        except Exception:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Qwen3 TTS indisponível. Confira se o Voz Studio está aberto."},
            )

    def _handle_qwen_audio(self, filename: str) -> None:
        try:
            status, body, _ = self._qwen_request(f"/outputs/{filename}", timeout=20)
            if status >= 400:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Locução indisponível."})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Qwen3 TTS indisponível. Confira se o Voz Studio está aberto."},
            )

    def _handle_list_voices(self) -> None:
        try:
            ensure_schema()
            result = execute_turso(
                """
                SELECT id, name, duration_sec, created_at
                FROM cloned_voices
                ORDER BY id DESC
                """
            )
            voices = []
            for row in result.get("rows", []):
                voices.append(
                    {
                        "id": int(row[0].get("value")),
                        "name": row[1].get("value"),
                        "durationSec": float(row[2].get("value") or 0),
                        "createdAt": row[3].get("value"),
                    }
                )
            self._send_json(HTTPStatus.OK, voices)
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Erro ao listar vozes: {exc}"},
            )

    def _load_voice_wav_bytes(self, voice_id: int) -> bytes | None:
        ensure_schema()
        result = execute_turso(
            "SELECT filename, wav_base64 FROM cloned_voices WHERE id = ? LIMIT 1",
            [voice_id],
        )
        rows = result.get("rows", [])
        if not rows:
            return None
        filename = rows[0][0].get("value")
        wav_b64 = rows[0][1].get("value")
        if wav_b64:
            return base64.b64decode(wav_b64)
        file_path = VOICES_DIR / str(filename)
        if file_path.exists():
            return file_path.read_bytes()
        return None

    def _handle_voice_audio(self, voice_id: int) -> None:
        try:
            body = self._load_voice_wav_bytes(voice_id)
            if body is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Voz não encontrada."})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_clone_voice(self) -> None:
        data = self._read_json_body(max_bytes=16 * 1024 * 1024)
        if data is None:
            return

        name = str(data.get("name", "")).strip()
        wav_b64 = str(data.get("wavBase64", "")).strip()
        cadastro_id = data.get("cadastroId")
        try:
            duration_sec = float(data.get("durationSec") or 0)
        except (TypeError, ValueError):
            duration_sec = 0.0

        if len(name) < 2 or len(name) > 80:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Informe um nome para a voz (2 a 80 caracteres)."})
            return

        if not wav_b64:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Envie o áudio WAV de referência."})
            return

        try:
            wav_bytes = base64.b64decode(wav_b64, validate=True)
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Áudio WAV inválido."})
            return

        if len(wav_bytes) < 44 or len(wav_bytes) > 10 * 1024 * 1024 or not wav_bytes.startswith(b"RIFF"):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "O áudio deve ser WAV válido de até 10 MB."})
            return

        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate() or 1
                duration_sec = round(frames / rate, 2)
        except wave.Error:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Arquivo WAV corrompido ou formato não suportado."})
            return

        if duration_sec < 1.0 or duration_sec > 30.0:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "A referência deve ter entre 1 e 30 segundos (requisito do Chatterbox Modal)."},
            )
            return

        try:
            ensure_schema()
            filename = f"{uuid.uuid4().hex}.wav"
            result = execute_turso(
                """
                INSERT INTO cloned_voices (cadastro_id, name, filename, duration_sec, wav_base64)
                VALUES (?, ?, ?, ?, ?)
                """,
                [cadastro_id, name, filename, duration_sec, wav_b64],
            )
            voice_id = result.get("last_insert_rowid")
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "voice": {
                        "id": int(voice_id) if voice_id is not None else None,
                        "name": name,
                        "durationSec": duration_sec,
                    },
                    "message": f'Voz "{name}" clonada e salva com sucesso!',
                },
            )
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"Erro ao salvar voz: {exc}"})

    def _handle_delete_voice(self, voice_id: int) -> None:
        try:
            ensure_schema()
            result = execute_turso("SELECT filename FROM cloned_voices WHERE id = ? LIMIT 1", [voice_id])
            rows = result.get("rows", [])
            if not rows:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Voz não encontrada."})
                return
            filename = rows[0][0].get("value")
            execute_turso("DELETE FROM cloned_voices WHERE id = ?", [voice_id])
            file_path = VOICES_DIR / str(filename)
            if file_path.exists():
                file_path.unlink()
            self._send_json(HTTPStatus.OK, {"ok": True})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    @staticmethod
    def _split_text_chunks(text: str, max_len: int = 280) -> list[str]:
        """Split narration into sentence-friendly chunks within Modal's 300-char limit."""
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) <= max_len:
            return [text]
        chunks: list[str] = []
        current = ""
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if len(sentence) > max_len:
                for word in sentence.split(" "):
                    if len(current) + len(word) + 1 <= max_len:
                        current = f"{current} {word}".strip()
                    else:
                        if current:
                            chunks.append(current)
                        current = word[:max_len]
            elif len(current) + len(sentence) + 1 <= max_len:
                current = f"{current} {sentence}".strip()
            else:
                if current:
                    chunks.append(current)
                current = sentence
        if current:
            chunks.append(current)
        return chunks

    @staticmethod
    def _concat_wavs(wav_parts: list[bytes]) -> bytes:
        if len(wav_parts) == 1:
            return wav_parts[0]
        out_buf = io.BytesIO()
        params = None
        frames_list: list[bytes] = []
        for part in wav_parts:
            with wave.open(io.BytesIO(part), "rb") as wf:
                if params is None:
                    params = wf.getparams()
                frames_list.append(wf.readframes(wf.getnframes()))
        with wave.open(out_buf, "wb") as out_wf:
            out_wf.setparams(params)
            for frames in frames_list:
                out_wf.writeframes(frames)
        return out_buf.getvalue()

    @staticmethod
    def _build_multipart(fields: dict[str, str], file_field: tuple[str, str, bytes] | None) -> tuple[bytes, str]:
        boundary = f"----MasterAudioBoundary{uuid.uuid4().hex}"
        body = io.BytesIO()
        for key, val in fields.items():
            body.write(f"--{boundary}\r\n".encode())
            body.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
            body.write(val.encode("utf-8"))
            body.write(b"\r\n")
        if file_field is not None:
            field_name, filename, file_bytes = file_field
            body.write(f"--{boundary}\r\n".encode())
            body.write(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: audio/wav\r\n\r\n".encode()
            )
            body.write(file_bytes)
            body.write(b"\r\n")
        body.write(f"--{boundary}--\r\n".encode())
        return body.getvalue(), f"multipart/form-data; boundary={boundary}"

    def _handle_modal_synthesize(self) -> None:
        data = self._read_json_body(max_bytes=64_000)
        if data is None:
            return

        modal_url = os.environ.get("MODAL_API_URL", DEFAULT_MODAL_API_URL).strip()
        modal_key = os.environ.get("MODAL_KEY", "").strip()
        modal_secret = os.environ.get("MODAL_SECRET", "").strip()

        if not modal_key or not modal_secret:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "ok": False,
                    "error": "Configure MODAL_KEY e MODAL_SECRET no arquivo .env para gerar na GPU do Modal.",
                },
            )
            return

        text = str(data.get("text", "")).strip()
        if not text:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Informe o texto da narração."})
            return

        voice_id = data.get("voiceId")
        exaggeration = str(data.get("exaggeration", "0.5"))
        cfg_weight = str(data.get("cfgWeight", "0.5"))

        ref_bytes: bytes | None = None
        if voice_id is not None and str(voice_id).strip() != "":
            try:
                vid = int(voice_id)
                ref_bytes = self._load_voice_wav_bytes(vid)
                if ref_bytes is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Voz clonada não encontrada."})
                    return
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

        chunks = self._split_text_chunks(text, max_len=280)
        wav_parts: list[bytes] = []

        for chunk in chunks:
            file_part = ("reference", "reference.wav", ref_bytes) if ref_bytes is not None else None
            payload, content_type = self._build_multipart(
                {
                    "text": chunk,
                    "exaggeration": exaggeration,
                    "cfg_weight": cfg_weight,
                },
                file_part,
            )
            req = urllib.request.Request(
                modal_url,
                data=payload,
                method="POST",
                headers={
                    "Content-Type": content_type,
                    "Modal-Key": modal_key,
                    "Modal-Secret": modal_secret,
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    wav_parts.append(resp.read())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if exc.code in (401, 403):
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"ok": False, "error": "MODAL_KEY ou MODAL_SECRET inválidos ou sem permissão."},
                    )
                    return
                self._send_json(
                    HTTPStatus.BAD_GATEWAY,
                    {"ok": False, "error": f"Erro no Modal ({exc.code}): {detail}"},
                )
                return
            except urllib.error.URLError as exc:
                self._send_json(
                    HTTPStatus.BAD_GATEWAY,
                    {"ok": False, "error": f"Falha ao conectar ao Modal: {exc.reason}"},
                )
                return

        try:
            final_wav = self._concat_wavs(wav_parts)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"Erro ao montar WAV: {exc}"})
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(final_wav)))
        self.end_headers()
        self.wfile.write(final_wav)

    @staticmethod
    def _slugify(value: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-_")
        return cleaned[:60]

    def _handle_list_folders(self) -> None:
        try:
            ensure_schema()
            host = self.headers.get("Host", "127.0.0.1:8000")
            scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"

            folders_res = execute_turso("SELECT name FROM image_folders ORDER BY name COLLATE NOCASE ASC")
            images_res = execute_turso(
                "SELECT folder_name, filename, size_bytes FROM uploaded_images ORDER BY id DESC"
            )

            by_folder: dict[str, list[dict[str, Any]]] = {}
            for row in folders_res.get("rows", []):
                by_folder[str(row[0].get("value"))] = []

            for row in images_res.get("rows", []):
                folder_name = str(row[0].get("value"))
                filename = str(row[1].get("value"))
                size_bytes = int(row[2].get("value") or 0)
                rel_url = f"/uploads/{folder_name}/{filename}"
                by_folder.setdefault(folder_name, []).append(
                    {
                        "filename": filename,
                        "url": f"{scheme}://{host}{rel_url}",
                        "path": rel_url,
                        "sizeBytes": size_bytes,
                    }
                )

            folders = [{"name": name, "files": files} for name, files in by_folder.items()]
            self._send_json(HTTPStatus.OK, folders)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _handle_create_folder(self) -> None:
        data = self._read_json_body()
        if data is None:
            return
        folder_name = self._slugify(str(data.get("name", "")))
        if len(folder_name) < 1:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Informe um nome válido para a pasta."})
            return
        try:
            ensure_schema()
            execute_turso("INSERT OR IGNORE INTO image_folders (name) VALUES (?)", [folder_name])
            self._send_json(HTTPStatus.CREATED, {"ok": True, "name": folder_name})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _handle_delete_folder(self, folder: str) -> None:
        try:
            ensure_schema()
            execute_turso("DELETE FROM uploaded_images WHERE folder_name = ?", [folder])
            execute_turso("DELETE FROM image_folders WHERE name = ?", [folder])
            self._send_json(HTTPStatus.OK, {"ok": True})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _handle_upload_png(self, folder: str) -> None:
        try:
            ensure_schema()
            exists_res = execute_turso("SELECT 1 FROM image_folders WHERE name = ? LIMIT 1", [folder])
            if not exists_res.get("rows"):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Pasta não encontrada."})
                return
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
            return

        data = self._read_json_body(max_bytes=16 * 1024 * 1024)
        if data is None:
            return

        raw_name = str(data.get("filename", "imagem.png"))
        stem = self._slugify(Path(raw_name).stem) or f"img-{uuid.uuid4().hex[:8]}"
        filename = f"{stem}.png"

        png_b64 = str(data.get("pngBase64", "")).strip()
        if not png_b64:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Envie uma imagem PNG."})
            return

        try:
            png_bytes = base64.b64decode(png_b64, validate=True)
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Arquivo PNG inválido."})
            return

        if len(png_bytes) > 10 * 1024 * 1024 or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Apenas imagens PNG válidas (até 10 MB) são aceitas."})
            return

        try:
            dup_res = execute_turso(
                "SELECT 1 FROM uploaded_images WHERE folder_name = ? AND filename = ? LIMIT 1",
                [folder, filename],
            )
            if dup_res.get("rows"):
                filename = f"{stem}-{uuid.uuid4().hex[:6]}.png"

            execute_turso(
                """
                INSERT INTO uploaded_images (folder_name, filename, size_bytes, png_base64)
                VALUES (?, ?, ?, ?)
                """,
                [folder, filename, len(png_bytes), png_b64],
            )
            host = self.headers.get("Host", "127.0.0.1:8000")
            scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
            rel_url = f"/uploads/{folder}/{filename}"
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "file": {
                        "filename": filename,
                        "url": f"{scheme}://{host}{rel_url}",
                        "path": rel_url,
                        "sizeBytes": len(png_bytes),
                    },
                },
            )
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _handle_serve_upload(self, folder: str, filename: str) -> None:
        try:
            ensure_schema()
            res = execute_turso(
                "SELECT png_base64 FROM uploaded_images WHERE folder_name = ? AND filename = ? LIMIT 1",
                [folder, filename],
            )
            rows = res.get("rows", [])
            if not rows:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Imagem não encontrada."})
                return
            body = base64.b64decode(str(rows[0][0].get("value")))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_delete_upload(self, folder: str, filename: str) -> None:
        try:
            ensure_schema()
            execute_turso(
                "DELETE FROM uploaded_images WHERE folder_name = ? AND filename = ?",
                [folder, filename],
            )
            self._send_json(HTTPStatus.OK, {"ok": True})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})


def run_server() -> None:
    port = int(os.environ.get("PORT", "8000"))
    ensure_schema()
    server = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    print(f"Master Audio server running at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
