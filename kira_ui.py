import os
import json
import math
import time
import asyncio
import threading
import datetime
import subprocess
import io
import wave
import urllib.parse
import traceback
from collections import deque
import tkinter as tk
import numpy as np
import sounddevice as sd
import speech_recognition as sr
import keyboard
import psutil
import edge_tts
import pygame
from dotenv import load_dotenv
from google import genai
from google.genai import types

# --- Rutas absolutas ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
CONFIG_PATH = os.path.join(BASE_DIR, "kira_config.json")
LOG_PATH = os.path.join(BASE_DIR, "kira_error.log")
AUDIO_TEMP = os.path.join(BASE_DIR, "kira_voz_temp.mp3")

# --- Voz neuronal (edge-tts) ---
# Opciones: "es-MX-DaliaNeural", "es-CO-SalomeNeural", "es-CO-GonzaloNeural", "es-ES-ElviraNeural"
VOZ_NEURAL = "es-MX-DaliaNeural"

# --- Parámetros de alcance y sensibilidad ---
GANANCIA_VOZ = 2.8      # Multiplicador digital para voz suave (sube a 3.5 si sigues lejos)
UMBRAL_MINIMO = 75      # Piso mínimo si el cuarto está en silencio total

pygame.mixer.init()

def registrar_log(mensaje):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            hora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"[{hora}] {mensaje}\n")
    except Exception:
        pass

CONFIG_DEFAULT = {
    "usuario": "Guille",
    "asistente": "Kira",
    "modos": {
        "gamer": {
            "frase": "Modo gamer activado. Lanzando Fortnite. Buena suerte en la partida.",
            "acciones": ["fortnite"]
        },
        "estudio": {
            "frase": "Modo estudio activado. Abriendo Visual Studio Code y YouTube. A darle duro.",
            "acciones": ["vscode", "youtube"]
        },
        "stream": {
            "frase": "Modo stream activado. Preparando OBS Studio y YouTube.",
            "acciones": ["obs", "youtube"]
        }
    }
}

def cargar_config():
    if not os.path.exists(CONFIG_PATH):
        guardar_config(CONFIG_DEFAULT)
        return json.loads(json.dumps(CONFIG_DEFAULT))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        registrar_log(f"Error cargando config: {e}")
        return json.loads(json.dumps(CONFIG_DEFAULT))

def guardar_config(config):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
    except Exception as e:
        registrar_log(f"Error guardando config: {e}")

load_dotenv(ENV_PATH)
api_key = os.getenv("GEMINI_API_KEY", "").strip().strip('"').strip("'")
client = genai.Client(api_key=api_key) if api_key else None

COLORES = {
    "reposo": ("#00e5ff", "#0c4a6e", "EN ESPERA  •  DI 'KIRA'"),
    "escuchando": ("#ff2e63", "#881337", "ESCUCHANDO..."),
    "pensando": ("#ffb703", "#78350f", "PROCESANDO..."),
    "hablando": ("#00f59b", "#065f46", "HABLANDO..."),
}

BG_COLOR = "#060913"
BORDER_IDLE = "#162238"

class KiraApp:
    def __init__(self, root):
        self.root = root
        self.config = cargar_config()
        self.voz_lock = threading.Lock()
        self.detener_voz = False
        self.umbral_mic = 140  # Se recalibra automáticamente al iniciar

        self.root.title(self.config["asistente"].upper())
        self.root.geometry("350x440")
        self.root.configure(bg=BG_COLOR)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.94)

        self._offset_x = 0
        self._offset_y = 0
        self.estado = "reposo"
        self.ocupado = False
        self.visible = True
        self.fase = 0.0
        self.escucha_activa = True

        # Modelo principal rápido (con respaldo a 2.5-flash)
        self.modelo_actual = "gemini-3.1-flash-lite"
        self.chat = self._crear_chat(self.modelo_actual)

        # --- Marco exterior luminoso ---
        self.frame_borde = tk.Frame(root, bg=BG_COLOR, highlightbackground=COLORES["reposo"][1], highlightthickness=1)
        self.frame_borde.pack(fill="both", expand=True, padx=1, pady=1)

        # --- Barra superior ---
        self.top_bar = tk.Frame(self.frame_borde, bg=BG_COLOR)
        self.top_bar.pack(fill="x", padx=14, pady=(12, 0))

        self.lbl_stats = tk.Label(
            self.top_bar, text="CPU --%  |  RAM --%", font=("Consolas", 8),
            fg="#475569", bg=BG_COLOR
        )
        self.lbl_stats.pack(side="left")

        self.btn_cerrar = tk.Label(
            self.top_bar, text="×", font=("Segoe UI", 14, "bold"),
            fg="#475569", bg=BG_COLOR, cursor="hand2"
        )
        self.btn_cerrar.pack(side="right")
        self.btn_cerrar.bind("<Button-1>", lambda e: self.cerrar_app())
        self.btn_cerrar.bind("<Enter>", lambda e: self.btn_cerrar.config(fg="#ff2e63"))
        self.btn_cerrar.bind("<Leave>", lambda e: self.btn_cerrar.config(fg="#475569"))

        self.btn_ocultar = tk.Label(
            self.top_bar, text="—", font=("Segoe UI", 11, "bold"),
            fg="#475569", bg=BG_COLOR, cursor="hand2"
        )
        self.btn_ocultar.pack(side="right", padx=(0, 10))
        self.btn_ocultar.bind("<Button-1>", lambda e: self.alternar_visibilidad())
        self.btn_ocultar.bind("<Enter>", lambda e: self.btn_ocultar.config(fg="#00e5ff"))
        self.btn_ocultar.bind("<Leave>", lambda e: self.btn_ocultar.config(fg="#475569"))

        # --- Título ---
        titulo_espaciado = "  ".join(self.config["asistente"].upper())
        self.lbl_titulo = tk.Label(
            self.frame_borde, text=titulo_espaciado, font=("Segoe UI", 15, "bold"),
            fg="#f1f5f9", bg=BG_COLOR
        )
        self.lbl_titulo.pack(pady=(2, 0))

        # --- Lienzo del Orbe ---
        self.canvas = tk.Canvas(
            self.frame_borde, width=280, height=250, bg=BG_COLOR, highlightthickness=0
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", lambda e: self.lanzar_activacion_manual())
        self.canvas.bind("<Button-3>", self.iniciar_arrastre)
        self.canvas.bind("<B3-Motion>", self.mover_ventana)

        # --- Etiqueta de estado ---
        self.lbl_estado = tk.Label(
            self.frame_borde, text=COLORES["reposo"][2], font=("Consolas", 9, "bold"),
            fg=COLORES["reposo"][0], bg=BG_COLOR
        )
        self.lbl_estado.pack(pady=(0, 4))

        # --- Ecualizador ---
        self.eq_canvas = tk.Canvas(
            self.frame_borde, width=160, height=22, bg=BG_COLOR, highlightthickness=0
        )
        self.eq_canvas.pack(pady=(0, 6))

        # --- Subtítulos ---
        msg_inicial = f"Calibrando micrófono...\nDi '{self.config['asistente']}' para empezar."
        if not api_key:
            msg_inicial = "Falta GEMINI_API_KEY en el archivo .env"
        self.lbl_texto = tk.Label(
            self.frame_borde, text=msg_inicial,
            font=("Segoe UI", 9), fg="#94a3b8", bg=BG_COLOR,
            wraplength=300, justify="center", height=3
        )
        self.lbl_texto.pack(pady=(0, 12))

        for widget in (self.frame_borde, self.top_bar, self.lbl_stats, self.lbl_titulo, self.lbl_estado, self.lbl_texto):
            widget.bind("<Button-1>", self.iniciar_arrastre)
            widget.bind("<B1-Motion>", self.mover_ventana)

        keyboard.add_hotkey("f8", self.lanzar_activacion_manual)
        keyboard.add_hotkey("f9", self.alternar_visibilidad)

        self.animar()
        self.actualizar_stats()
        threading.Thread(target=self._iniciar_sistemas, daemon=True).start()

    def _iniciar_sistemas(self):
        self._calibrar_microfono()
        threading.Thread(target=self.bucle_escucha_continua, daemon=True).start()
        self.hablar(f"{self.config['asistente']} en línea. Hola {self.config['usuario']}.")

    def _calibrar_microfono(self, fs=16000, duracion=1.0):
        """Mide el ruido de fondo durante 1 segundo y ajusta el umbral automáticamente."""
        try:
            muestras = int(fs * duracion)
            grabacion = sd.rec(muestras, samplerate=fs, channels=1, dtype='int16')
            sd.wait()
            ruido_base = np.abs(grabacion).mean()
            # Ajusta un poco por encima del ambiente para detectar voz suave sin falsos positivos
            self.umbral_mic = max(UMBRAL_MINIMO, int(ruido_base * 1.9 + 25))
            print(f"🎙️ Micrófono calibrado | Ruido base: {ruido_base:.1f} | Umbral activo: {self.umbral_mic}")
            self.cambiar_estado("reposo", f"Listo (alcance optimizado).\nDi '{self.config['asistente']}' o presiona F8.")
        except Exception as e:
            registrar_log(f"Error calibrando micrófono: {e}")

    def _obtener_system_prompt(self):
        return (
            f"Eres {self.config['asistente']}, el asistente personal de voz inteligente de {self.config['usuario']}. "
            "Responde siempre en español de forma natural, con actitud cool, directa y breve "
            "(máximo 2 oraciones cortas). No uses asteriscos, emojis ni formato Markdown "
            "porque tu respuesta se va a leer en voz alta."
        )

    def _crear_chat(self, modelo):
        if not client:
            return None
        try:
            return client.chats.create(
                model=modelo,
                config=types.GenerateContentConfig(
                    system_instruction=self._obtener_system_prompt(),
                    temperature=0.7,
                ),
            )
        except Exception as e:
            registrar_log(f"Error creando chat ({modelo}): {e}")
            return None

    def cerrar_app(self):
        self.escucha_activa = False
        try:
            pygame.mixer.quit()
        except Exception:
            pass
        os._exit(0)

    def alternar_visibilidad(self, mostrar=None):
        def _accion():
            self.visible = (not self.visible) if mostrar is None else mostrar
            if self.visible:
                self.root.deiconify()
                self.root.attributes("-topmost", True)
            else:
                self.root.withdraw()
        self.root.after(0, _accion)

    def iniciar_arrastre(self, event):
        self._offset_x = event.x_root - self.root.winfo_x()
        self._offset_y = event.y_root - self.root.winfo_y()

    def mover_ventana(self, event):
        x = event.x_root - self._offset_x
        y = event.y_root - self._offset_y
        self.root.geometry(f"+{x}+{y}")

    def actualizar_stats(self):
        if self.visible:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            self.lbl_stats.config(text=f"CPU {cpu:4.1f}%  |  RAM {ram:4.1f}%")
        self.root.after(2000, self.actualizar_stats)

    def cambiar_estado(self, nuevo_estado, mensaje=None):
        def actualizar():
            self.estado = nuevo_estado
            color, brillo, etiqueta = COLORES[nuevo_estado]
            if nuevo_estado == "reposo":
                etiqueta = f"EN ESPERA  •  DI '{self.config['asistente'].upper()}'"
            self.lbl_estado.config(text=etiqueta, fg=color)
            self.frame_borde.config(highlightbackground=brillo)
            if mensaje is not None:
                self.lbl_texto.config(text=mensaje)
        self.root.after(0, actualizar)

    def animar(self):
        if self.visible:
            self.canvas.delete("all")
            self.eq_canvas.delete("all")

            cx, cy = 140, 125
            color, brillo, _ = COLORES[self.estado]

            if self.estado == "reposo":
                self.fase += 0.05
                pulso = math.sin(self.fase) * 4
                r_base = 58 + pulso
                vel_giro = 22
            elif self.estado == "escuchando":
                self.fase += 0.20
                pulso = math.sin(self.fase) * 11
                r_base = 62 + pulso
                vel_giro = 75
            elif self.estado == "pensando":
                self.fase += 0.16
                pulso = math.sin(self.fase * 2) * 4
                r_base = 60 + pulso
                vel_giro = 110
            else:
                self.fase += 0.28
                pulso = abs(math.sin(self.fase)) * 12
                r_base = 60 + pulso
                vel_giro = 60

            r_ticks = r_base + 30
            ang_base_ticks = -self.fase * 15
            for i in range(12):
                ang = math.radians(ang_base_ticks + i * 30)
                x1 = cx + math.cos(ang) * (r_ticks - 5)
                y1 = cy + math.sin(ang) * (r_ticks - 5)
                x2 = cx + math.cos(ang) * (r_ticks + 2)
                y2 = cy + math.sin(ang) * (r_ticks + 2)
                self.canvas.create_line(x1, y1, x2, y2, fill=brillo, width=2)

            self.canvas.create_oval(
                cx - r_base - 22, cy - r_base - 22,
                cx + r_base + 22, cy + r_base + 22,
                outline=BORDER_IDLE, width=1
            )
            self.canvas.create_oval(
                cx - r_base - 8, cy - r_base - 8,
                cx + r_base + 8, cy + r_base + 8,
                outline=brillo, width=4
            )

            angulo = (self.fase * vel_giro) % 360
            for offset, ext, grosor in ((0, 80, 3), (120, 60, 2), (240, 80, 3)):
                self.canvas.create_arc(
                    cx - r_base - 15, cy - r_base - 15,
                    cx + r_base + 15, cy + r_base + 15,
                    start=angulo + offset, extent=ext, style="arc",
                    outline=color, width=grosor
                )

            self.canvas.create_oval(
                cx - r_base, cy - r_base,
                cx + r_base, cy + r_base,
                outline=color, width=2
            )

            r_nuc_ext = r_base * 0.56
            r_nuc_int = r_base * 0.34
            self.canvas.create_oval(
                cx - r_nuc_ext, cy - r_nuc_ext,
                cx + r_nuc_ext, cy + r_nuc_ext,
                fill=brillo, outline=color, width=1
            )
            self.canvas.create_oval(
                cx - r_nuc_int, cy - r_nuc_int,
                cx + r_nuc_int, cy + r_nuc_int,
                fill=color, outline=""
            )

            num_barras = 15
            ancho_barra = 6
            espacio = 4
            x_inicio = (160 - (num_barras * (ancho_barra + espacio) - espacio)) / 2
            for i in range(num_barras):
                if self.estado in ("escuchando", "hablando"):
                    altura = 4 + abs(math.sin(self.fase * 1.4 + i * 0.6)) * 16
                elif self.estado == "pensando":
                    altura = 4 + abs(math.sin(self.fase * 2.0 + i * 0.9)) * 8
                else:
                    altura = 3
                x1 = x_inicio + i * (ancho_barra + espacio)
                y1 = 11 - altura / 2
                y2 = 11 + altura / 2
                self.eq_canvas.create_rectangle(x1, y1, x1 + ancho_barra, y2, fill=color, outline="")

        self.root.after(40, self.animar)

    async def _generar_mp3(self, texto):
        com = edge_tts.Communicate(texto, VOZ_NEURAL, rate="+2%", pitch="+0Hz")
        await com.save(AUDIO_TEMP)

    def hablar(self, texto):
        if not texto:
            return
        print(f"🔊 {self.config['asistente']}: {texto}")
        self.cambiar_estado("hablando", texto)
        self.detener_voz = False
        with self.voz_lock:
            try:
                if pygame.mixer.music.get_busy():
                    pygame.mixer.music.stop()
                pygame.mixer.music.unload()

                asyncio.run(self._generar_mp3(texto))

                pygame.mixer.music.load(AUDIO_TEMP)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy() and not self.detener_voz:
                    time.sleep(0.04)
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
            except Exception as e:
                registrar_log(f"Error TTS neuronal: {e}")

    def _grabar_audio(self, fs=16000, max_seg=5, silencio_corte=0.6, respetar_ocupado=False):
        """Grabación rápida (60 ms) con buffer previo (pre-roll) para no cortar sílabas."""
        bloque = int(fs * 0.06)
        pre_buffer = deque(maxlen=5)  # Guarda los últimos ~300 ms antes de detectar voz
        chunks = []
        hablo = False
        silencios = 0
        max_bloques = int(max_seg / 0.06)
        bloques_corte = int(silencio_corte / 0.06)

        try:
            with sd.InputStream(samplerate=fs, channels=1, dtype='int16', blocksize=bloque) as stream:
                for _ in range(max_bloques):
                    if not self.escucha_activa or (respetar_ocupado and self.ocupado):
                        return None
                    data, _ = stream.read(bloque)
                    energia = np.abs(data).mean()

                    if energia > self.umbral_mic:
                        if not hablo:
                            hablo = True
                            chunks.extend(list(pre_buffer))  # Añade el inicio de la palabra
                        silencios = 0
                        chunks.append(data.copy())
                    elif hablo:
                        chunks.append(data.copy())
                        silencios += 1
                        if silencios >= bloques_corte:
                            break
                    else:
                        pre_buffer.append(data.copy())
        except Exception as e:
            registrar_log(f"Error de micrófono: {e}")
            return None

        if not hablo or not chunks:
            return None

        audio = np.concatenate(chunks, axis=0)
        # Pre-amplificación digital (boost) con recorte seguro para voz suave
        audio_amp = np.clip(audio.astype(np.float32) * GANANCIA_VOZ, -32768, 32767).astype(np.int16)
        return audio_amp

    def _transcribir(self, audio, fs=16000):
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(fs)
            wf.writeframes(audio.tobytes())
        buffer.seek(0)

        r = sr.Recognizer()
        with sr.AudioFile(buffer) as source:
            audio_data = r.record(source)
            try:
                return r.recognize_google(audio_data, language="es-CO")
            except (sr.UnknownValueError, sr.RequestError):
                return ""

    def _sesion_conversacion(self, orden_inicial=""):
        """Mantiene la charla activa sin repetir 'Kira' en cada turno."""
        self.ocupado = True
        palabras_salida = ("gracias", "listo", "chao", "adiós", "adios", "eso es todo", "nada más", "nada mas")
        try:
            orden = orden_inicial
            if not orden:
                self.alternar_visibilidad(True)
                self.hablar(f"Dime, {self.config['usuario']}.")

            while self.escucha_activa:
                if not orden:
                    self.cambiar_estado("escuchando", "Te escucho... (habla sin decir Kira)")
                    audio = self._grabar_audio(max_seg=6, silencio_corte=0.65)
                    if audio is None:
                        break
                    self.cambiar_estado("pensando", "Entendiendo...")
                    orden = self._transcribir(audio)
                    if not orden:
                        break

                print(f"🗣️ Tú: {orden}")
                low = orden.lower().strip(" ,.!?")
                if any(p == low or low.startswith(p + " ") for p in palabras_salida):
                    self.hablar("Con gusto. Aquí estoy si me necesitas.")
                    break

                seguir = self.ejecutar_comando(orden)
                if not seguir:
                    break

                orden = ""
        finally:
            self.ocupado = False
            self.cambiar_estado("reposo")

    def bucle_escucha_continua(self):
        print(f"🎤 Escucha continua activa. Di '{self.config['asistente']}'...")
        palabras_clave = (self.config["asistente"].lower(), "kira", "quira", "kiera", "cira")
        while self.escucha_activa:
            if self.ocupado:
                sd.sleep(100)
                continue
            audio = self._grabar_audio(max_seg=4, silencio_corte=0.55, respetar_ocupado=True)
            if audio is None or self.ocupado:
                continue
            texto = self._transcribir(audio)
            if not texto:
                continue
            print(f"👂 Fondo: {texto}")
            low = texto.lower()
            clave = next((p for p in palabras_clave if p in low), None)
            if clave:
                partes = low.split(clave, 1)
                orden = partes[1].strip(" ,.!?") if len(partes) > 1 else ""
                self._sesion_conversacion(orden)

    def lanzar_activacion_manual(self):
        if self.estado == "hablando":
            self.detener_voz = True
            return
        if self.ocupado:
            return
        threading.Thread(target=self._sesion_conversacion, args=("",), daemon=True).start()

    def _ejecutar_accion(self, accion):
        if accion == "fortnite":
            os.system("start com.epicgames.launcher://apps/fn%3A4fe75bbc5a674f4f9b356b5c90567da5%3AFortnite?action=launch&silent=true")
        elif accion == "obs":
            obs_path = r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"
            if os.path.exists(obs_path):
                subprocess.Popen([obs_path], cwd=os.path.dirname(obs_path))
        elif accion == "vscode":
            os.system("code")
        elif accion == "youtube":
            os.system("start https://www.youtube.com")
        elif accion == "steam":
            os.system("start steam://open/main")

    def consultar_ia(self, pregunta):
        if not client:
            return "Falta tu clave GEMINI_API_KEY en el archivo .env."

        ultimo_error = ""
        for modelo in ("gemini-3.1-flash-lite", "gemini-2.5-flash"):
            try:
                if self.chat is None or modelo != self.modelo_actual:
                    self.modelo_actual = modelo
                    self.chat = self._crear_chat(modelo)
                resp = self.chat.send_message(pregunta)
                return resp.text.strip()
            except Exception as e:
                ultimo_error = str(e)
                registrar_log(f"Error API ({modelo}): {ultimo_error}\n{traceback.format_exc()}")

        return f"Error de nube: {ultimo_error[:110]}"

    def ejecutar_comando(self, comando_original):
        if not comando_original:
            return False

        comando = comando_original.lower()
        self.cambiar_estado("pensando", f"Tú: \"{comando_original}\"")

        # --- Autoguardado: Cambiar nombre de usuario ---
        if "cambia mi nombre a " in comando or "cámbiame el nombre a " in comando or "llámame " in comando:
            for prefijo in ("cambia mi nombre a ", "cámbiame el nombre a ", "llámame "):
                if prefijo in comando:
                    nuevo_nombre = comando_original[comando.index(prefijo) + len(prefijo):].strip(" .!?").title()
                    if nuevo_nombre:
                        self.config["usuario"] = nuevo_nombre
                        guardar_config(self.config)
                        self.chat = self._crear_chat(self.modelo_actual)
                        self.hablar(f"Listo, guardado. A partir de ahora te llamaré {nuevo_nombre}.")
                        return True

        # --- Autoguardado: Crear un nuevo modo ---
        if "crea el modo " in comando or "agrega el modo " in comando or "crear modo " in comando:
            for prefijo in ("crea el modo ", "agrega el modo ", "crear modo "):
                if prefijo in comando:
                    nombre_modo = comando.split(prefijo, 1)[1].strip(" .!?")
                    if nombre_modo:
                        self.config["modos"][nombre_modo] = {
                            "frase": f"Modo {nombre_modo} activado. Todo listo.",
                            "acciones": []
                        }
                        guardar_config(self.config)
                        self.hablar(f"Listo, guardé el modo {nombre_modo}. Puedes añadirle apps en kira_config.json.")
                        return True

        # --- Activar modos guardados ---
        for nombre_modo, datos_modo in self.config.get("modos", {}).items():
            if f"modo {nombre_modo}" in comando:
                self.hablar(datos_modo.get("frase", f"Modo {nombre_modo} activado."))
                for acc in datos_modo.get("acciones", []):
                    self._ejecutar_accion(acc)
                return False

        # --- Visibilidad ---
        if "escóndete" in comando or "ocúltate" in comando or "minimiza" in comando:
            self.hablar("Entrando en modo sigilo.")
            self.alternar_visibilidad(False)
            return False
        elif "muéstrate" in comando or "aparece" in comando:
            self.alternar_visibilidad(True)
            self.hablar("Aquí estoy, listo.")
            return True

        # --- Sistema y Apps ---
        elif "hora" in comando:
            hora = datetime.datetime.now().strftime("%I:%M %p")
            self.hablar(f"Son las {hora}.")
            return True

        elif "estado" in comando or "rendimiento" in comando or "recursos" in comando:
            cpu = psutil.cpu_percent(interval=0.4)
            ram = psutil.virtual_memory().percent
            self.hablar(f"Procesador al {cpu} por ciento y memoria RAM al {ram} por ciento.")
            return True

        elif "steam" in comando:
            self.hablar("Abriendo Steam. ¿A qué vamos a jugar?")
            self._ejecutar_accion("steam")
            return True

        elif "obs" in comando:
            self.hablar("Ejecutando OBS Studio.")
            self._ejecutar_accion("obs")
            return False

        elif "fortnite" in comando:
            self.hablar("Iniciando Fortnite. Buena suerte en la partida.")
            self._ejecutar_accion("fortnite")
            return False

        elif "youtube" in comando:
            self.hablar("Abriendo YouTube.")
            self._ejecutar_accion("youtube")
            return True

        elif "busca " in comando or "buscar " in comando:
            termino = comando.split("busca", 1)[1].replace("r ", "", 1).strip()
            self.hablar(f"Buscando {termino} en Google.")
            url = f"https://www.google.com/search?q={urllib.parse.quote(termino)}"
            os.system(f"start {url}")
            return True

        # --- Controles multimedia ---
        elif "sube el volumen" in comando or "más volumen" in comando:
            for _ in range(5):
                keyboard.send("volume up")
            self.hablar("Subiendo el volumen.")
            return True

        elif "baja el volumen" in comando or "menos volumen" in comando:
            for _ in range(5):
                keyboard.send("volume down")
            self.hablar("Bajando el volumen.")
            return True

        elif "silencia" in comando or "mute" in comando:
            keyboard.send("volume mute")
            self.hablar("Audio silenciado.")
            return False

        elif "pausa" in comando or "reproduce" in comando or "play" in comando:
            keyboard.send("play/pause media")
            self.hablar("Listo.")
            return False

        elif "apágate" in comando or "cerrar asistente" in comando or "descansa" in comando:
            self.hablar("Sistemas apagados. Nos vemos luego.")
            self.cerrar_app()
            return False

        # --- IA con memoria ---
        else:
            respuesta = self.consultar_ia(comando_original)
            self.hablar(respuesta)
            return True

if __name__ == "__main__":
    root = tk.Tk()
    app = KiraApp(root)
    root.mainloop()