import os
import io
import gc
import json
import time
import socket
import datetime
import subprocess
import psutil
import keyboard
import mss
from PIL import Image
from dotenv import load_dotenv
from google import genai
from google.genai import types

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
MEMORIA_PATH = os.path.join(BASE_DIR, "kira_memory.json")
GHELPER_CONFIG = os.path.join(os.getenv("APPDATA", ""), "GHelper", "config.json")

load_dotenv(ENV_PATH)
API_KEY = os.getenv("GEMINI_API_KEY", "").strip().strip('"').strip("'")

COLORES_TECLADO = {
    "rojo": -65536, "azul": -16776961, "verde": -16711936,
    "blanco": -1, "morado": -8388480, "cian": -16711681,
    "amarillo": -256, "naranja": -23296,
}

MEMORIA_DEFAULT = {
    "trato": {"nombre": "Guille", "apodo": "", "frecuencia": "baja"},
    "notas": [],
    "rutinas": {}
}

def cargar_memoria():
    if not os.path.exists(MEMORIA_PATH):
        guardar_memoria(MEMORIA_DEFAULT)
        return json.loads(json.dumps(MEMORIA_DEFAULT))
    try:
        with open(MEMORIA_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return json.loads(json.dumps(MEMORIA_DEFAULT))

def guardar_memoria(mem):
    with open(MEMORIA_PATH, "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=4, ensure_ascii=False)

# ==============================================================================
# HERRAMIENTAS (Function Calling)
# ==============================================================================

def ejecutar_comando_windows(comando: str) -> str:
    """
    Ejecuta un comando en PowerShell/CMD de Windows para abrir o cerrar programas,
    consultar procesos, archivos, hora, volumen, etc.
    Ejemplos:
      - Cerrar Fortnite: taskkill /F /IM FortniteClient-Win64-Shipping.exe /T
      - Abrir Steam: start steam://open/main
      - Abrir YouTube Music: start https://music.youtube.com
    """
    cmd_low = comando.lower()
    if any(p in cmd_low for p in ("shutdown", "stop-computer", "restart-computer")):
        return "Seguridad: No ejecutes comandos de apagado desde aquí. Si el usuario quiere apagar el computador, confirma primero."

    try:
        res = subprocess.run(
            comando, shell=True, capture_output=True, text=True, timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        salida = (res.stdout + "\n" + res.stderr).strip()
        return salida[:800] if salida else f"Comando ejecutado (código {res.returncode})."
    except Exception as e:
        return f"Error ejecutando comando: {e}"

def controlar_ghelper(accion: str, valor: str = "") -> str:
    """
    Lee o controla G-Helper (ASUS TUF) sin tocar el plan de energía de Windows.
    accion: 'estado', 'modo', 'color_teclado'
    valor: para 'modo' -> 'equilibrio', 'turbo' o 'silencio'.
           para 'color_teclado' -> 'rojo', 'azul', 'verde', 'blanco', 'morado', 'cian', 'amarillo', 'naranja'.
    """
    if not os.path.exists(GHELPER_CONFIG):
        return "No encontré la configuración de G-Helper."
    try:
        with open(GHELPER_CONFIG, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return f"Error leyendo G-Helper: {e}"

    if accion == "estado":
        nombres = {0: "equilibrio", 1: "turbo", 2: "silencio"}
        modo = nombres.get(data.get("performance_mode", 0), "desconocido")
        c_val = data.get("aura_color", data.get("color"))
        color = next((k for k, v in COLORES_TECLADO.items() if v == c_val), "personalizado")
        return f"G-Helper está en modo {modo} y el teclado está en color {color}."

    if accion == "modo":
        mapa = {"equilibrio": 0, "equilibrado": 0, "rendimiento": 0, "turbo": 1, "silencio": 2}
        obj = mapa.get(valor.lower(), 0)
        actual = data.get("performance_mode", 0)
        if actual == obj:
            return f"G-Helper ya está en modo {valor}."
        pasos = (obj - actual) % 3
        for _ in range(pasos):
            keyboard.send("ctrl+shift+f5")
            time.sleep(0.25)
        return f"Modo cambiado a {valor} en G-Helper."

    if accion == "color_teclado":
        c_int = COLORES_TECLADO.get(valor.lower())
        if c_int is None:
            return f"Color {valor} no disponible. Disponibles: {', '.join(COLORES_TECLADO.keys())}."
        data["aura_color"] = c_int
        if "color" in data:
            data["color"] = c_int
        data["aura_mode"] = 0
        with open(GHELPER_CONFIG, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        ruta_exe = None
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                if proc.info["name"] and "ghelper" in proc.info["name"].lower() and proc.info["exe"]:
                    ruta_exe = proc.info["exe"]
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        if ruta_exe:
            subprocess.run(["taskkill", "/F", "/IM", "GHelper.exe"], creationflags=subprocess.CREATE_NO_WINDOW)
            time.sleep(0.4)
            subprocess.Popen([ruta_exe], creationflags=subprocess.CREATE_NO_WINDOW)
            return f"Teclado cambiado a color {valor}."
        return f"Color {valor} guardado en G-Helper (reinicia G-Helper para aplicarlo)."

    return "Acción no válida para G-Helper."

def estado_del_pc() -> str:
    """Devuelve CPU, RAM, espacio libre en disco y porcentaje de batería."""
    cpu = psutil.cpu_percent(interval=0.3)
    ram = psutil.virtual_memory().percent
    disco = psutil.disk_usage(os.path.splitdrive(BASE_DIR)[0] + "\\").free / (1024 ** 3)
    bat = psutil.sensors_battery()
    txt_bat = f", batería al {bat.percent}%" if bat else ""
    return f"CPU {cpu:.1f}%, RAM {ram:.1f}%, {disco:.0f} GB libres{txt_bat}."

def guardar_memoria_usuario(clave: str, valor: str) -> str:
    """
    Guarda un dato, preferencia, apodo o nota que el usuario quiera que Kira recuerde.
    Ejemplos: clave='apodo' valor='Jefe', clave='frecuencia_nombre' valor='nula', clave='nota' valor='...'
    """
    mem = cargar_memoria()
    if clave in ("apodo", "nombre"):
        mem["trato"]["apodo"] = valor
    elif clave == "frecuencia_nombre":
        mem["trato"]["frecuencia"] = valor
    else:
        mem["notas"].append({"fecha": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "clave": clave, "valor": valor})
    guardar_memoria(mem)
    return f"Guardado en memoria: {clave} = {valor}."

def leer_memoria_usuario() -> str:
    """Lee las preferencias, trato y notas guardadas del usuario."""
    return json.dumps(cargar_memoria(), ensure_ascii=False)

def ver_pantalla(pregunta: str) -> str:
    """
    Toma una captura temporal de la pantalla en RAM (comprimida a JPEG ligero),
    la envía a Gemini para responder la pregunta y la elimina de la memoria de inmediato.
    Úsala cuando el usuario pida leer algo en pantalla, ver un resultado (ej. Fast.com),
    identificar una pestaña o revisar un error visible.
    """
    if not API_KEY:
        return "Falta tu GEMINI_API_KEY en el archivo .env."

    img = None
    buf = None
    imagen_bytes = None
    try:
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            raw = sct.grab(monitor)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        img.thumbnail((1280, 720))

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75, optimize=True)
        imagen_bytes = buf.getvalue()

        img.close()
        buf.close()
        del img, buf
        img, buf = None, None

        temp_client = genai.Client(api_key=API_KEY)
        resp = temp_client.models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=[
                types.Part.from_bytes(data=imagen_bytes, mime_type="image/jpeg"),
                f"Responde en español de forma muy breve y directa (sin Markdown ni emojis) a esto: {pregunta}",
            ],
        )
        return (resp.text or "No logré distinguir nada claro en la pantalla.").strip()
    except Exception as e:
        return f"No pude analizar la pantalla: {str(e)[:100]}"
    finally:
        if img is not None:
            try: img.close()
            except Exception: pass
        if buf is not None:
            try: buf.close()
            except Exception: pass
        del img, buf, imagen_bytes
        gc.collect()

# ==============================================================================
# CLASE DEL CEREBRO (Gemini + Function Calling automático)
# ==============================================================================

class KiraBrain:
    def __init__(self):
        self.client = genai.Client(api_key=API_KEY) if API_KEY else None
        self.tools = [
            ejecutar_comando_windows,
            controlar_ghelper,
            estado_del_pc,
            guardar_memoria_usuario,
            leer_memoria_usuario,
            ver_pantalla,
        ]
        self.chat = self._crear_chat()

    def _system_prompt(self):
        mem = cargar_memoria()
        trato = mem.get("trato", {})
        nombre = trato.get("apodo") or trato.get("nombre", "Guille")
        freq = trato.get("frecuencia", "baja")
        regla = (
            "NO uses el nombre del usuario, háblale de 'tú'." if freq == "nula"
            else f"Usa '{nombre}' muy rara vez; habla normal en segunda persona ('tú')."
        )
        return (
            "Eres Kira, una asistente de voz 100% femenina, inteligente, cool y directa. "
            "Habla siempre en femenino cuando te refieras a ti misma ('estoy lista', 'conectada'). "
            f"{regla} "
            "Tienes herramientas para controlar Windows, G-Helper (modos silencio/equilibrio/turbo y color del teclado), "
            "ver el estado del PC, ver la pantalla en RAM y guardar/leer tu memoria. Úsalas siempre que sea necesario sin pedir permiso. "
            "Para controlar música (play/pausa/siguiente), usa PowerShell/keyboard con la tecla 'play/pause media' "
            "y para YouTube Music abre directamente 'start https://music.youtube.com'. "
            "REGLA DE SEGURIDAD CRÍTICA: Si el usuario dice 'apágate', 'ciérrate' o 'descansa', "
            "se refiere a cerrar tu programa (Kira), NUNCA a apagar el computador. "
            "Solo puedes hablar de apagar o hibernar el computador si el usuario dice explícitamente 'apaga el computador' o 'apagar el PC'. "
            "Responde en máximo 2 oraciones cortas, sin Markdown ni emojis porque se leerá en voz alta."
        )

    def _crear_chat(self):
        if not self.client:
            return None
        return self.client.chats.create(
            model="gemini-3.1-flash-lite",
            config=types.GenerateContentConfig(
                system_instruction=self._system_prompt(),
                tools=self.tools,
                temperature=0.6,
            ),
        )

    def preguntar(self, texto: str) -> str:
        if not self.client:
            return "Falta tu GEMINI_API_KEY en el archivo .env."
        try:
            resp = self.chat.send_message(texto)
            return (resp.text or "Listo.").strip()
        except Exception as e:
            return f"Tuve un problema al procesar eso: {str(e)[:100]}"

    def hay_internet(self):
        try:
            socket.create_connection(("8.8.8.8", 53), timeout=2.0).close()
            return True
        except OSError:
            return False