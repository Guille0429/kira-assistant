import os
import math
import threading
import datetime
import subprocess
import io
import wave
import tkinter as tk
import numpy as np
import sounddevice as sd
import speech_recognition as sr
import pyttsx3
import keyboard
import psutil
from dotenv import load_dotenv
from google import genai
from google.genai import types

# --- Cargar clave de Gemini desde .env ---
load_dotenv()
api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    raise ValueError("No se encontró GEMINI_API_KEY en el archivo .env")

client = genai.Client(api_key=api_key)

SYSTEM_PROMPT = (
    "Eres Nova, el asistente personal de voz de Guille. "
    "Responde siempre en español de forma natural, cercana, directa y breve "
    "(máximo 2 o 3 oraciones cortas). No uses asteriscos, emojis ni formato Markdown "
    "porque tu respuesta se va a leer en voz alta."
)

# --- Paleta de colores (Principal, Brillo suave, Etiqueta) ---
COLORES = {
    "reposo": ("#00e5ff", "#0c4a6e", "EN ESPERA  •  F8"),
    "escuchando": ("#ff2e63", "#881337", "ESCUCHANDO... (F8 PARA PARAR)"),
    "pensando": ("#ffb703", "#78350f", "PROCESANDO..."),
    "hablando": ("#00f59b", "#065f46", "HABLANDO..."),
}

BG_COLOR = "#060913"
BORDER_IDLE = "#162238"

class NovaApp:
    def __init__(self, root):
        self.root = root
        self.root.title("NOVA")
        self.root.geometry("350x440")
        self.root.configure(bg=BG_COLOR)
        self.root.overrideredirect(True)        # Sin bordes de Windows
        self.root.attributes("-topmost", True)  # Siempre visible
        self.root.attributes("-alpha", 0.94)    # Transparencia sutil

        # Variables de arrastre
        self._offset_x = 0
        self._offset_y = 0

        # Variables de estado y grabación
        self.estado = "reposo"
        self.ocupado = False
        self.grabando = False
        self.chunks_audio = []
        self.fase = 0.0

        # Configuración de voz (Offline, 0% GPU)
        self.engine = pyttsx3.init()
        self.engine.setProperty('rate', 165)
        for voice in self.engine.getProperty('voices'):
            if "spanish" in voice.name.lower() or "es-" in voice.id.lower() or "helena" in voice.name.lower():
                self.engine.setProperty('voice', voice.id)
                break

        # --- Marco exterior luminoso ---
        self.frame_borde = tk.Frame(root, bg=BG_COLOR, highlightbackground=COLORES["reposo"][1], highlightthickness=1)
        self.frame_borde.pack(fill="both", expand=True, padx=1, pady=1)

        # --- Barra superior minimalista ---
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
        self.btn_cerrar.bind("<Button-1>", lambda e: os._exit(0))
        self.btn_cerrar.bind("<Enter>", lambda e: self.btn_cerrar.config(fg="#ff2e63"))
        self.btn_cerrar.bind("<Leave>", lambda e: self.btn_cerrar.config(fg="#475569"))

        # --- Título central ---
        self.lbl_titulo = tk.Label(
            self.frame_borde, text="N  O  V  A", font=("Segoe UI", 15, "bold"),
            fg="#f1f5f9", bg=BG_COLOR
        )
        self.lbl_titulo.pack(pady=(2, 0))

        # --- Lienzo del Orbe / Reactor ---
        self.canvas = tk.Canvas(
            self.frame_borde, width=280, height=250, bg=BG_COLOR, highlightthickness=0
        )
        self.canvas.pack()

        # Clic izquierdo en el núcleo: iniciar/detener | Clic derecho: arrastrar
        self.canvas.bind("<Button-1>", lambda e: self.lanzar_activacion())
        self.canvas.bind("<Button-3>", self.iniciar_arrastre)
        self.canvas.bind("<B3-Motion>", self.mover_ventana)

        # --- Etiqueta de estado ---
        self.lbl_estado = tk.Label(
            self.frame_borde, text=COLORES["reposo"][2], font=("Consolas", 9, "bold"),
            fg=COLORES["reposo"][0], bg=BG_COLOR
        )
        self.lbl_estado.pack(pady=(0, 4))

        # --- Ecualizador de audio ---
        self.eq_canvas = tk.Canvas(
            self.frame_borde, width=160, height=22, bg=BG_COLOR, highlightthickness=0
        )
        self.eq_canvas.pack(pady=(0, 6))

        # --- Cuadro de subtítulos ---
        self.lbl_texto = tk.Label(
            self.frame_borde, text="Clic en el núcleo o F8 para hablar.",
            font=("Segoe UI", 9), fg="#94a3b8", bg=BG_COLOR,
            wraplength=290, justify="center", height=3
        )
        self.lbl_texto.pack(pady=(0, 12))

        # Hacer arrastrable toda la zona del fondo, barra y título
        for widget in (self.frame_borde, self.top_bar, self.lbl_stats, self.lbl_titulo, self.lbl_estado, self.lbl_texto):
            widget.bind("<Button-1>", self.iniciar_arrastre)
            widget.bind("<B1-Motion>", self.mover_ventana)

        # Iniciar bucles y atajo global F8
        self.animar()
        self.actualizar_stats()
        keyboard.add_hotkey("f8", self.lanzar_activacion)

    def iniciar_arrastre(self, event):
        self._offset_x = event.x_root - self.root.winfo_x()
        self._offset_y = event.y_root - self.root.winfo_y()

    def mover_ventana(self, event):
        x = event.x_root - self._offset_x
        y = event.y_root - self._offset_y
        self.root.geometry(f"+{x}+{y}")

    def actualizar_stats(self):
        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory().percent
        self.lbl_stats.config(text=f"CPU {cpu:4.1f}%  |  RAM {ram:4.1f}%")
        self.root.after(2000, self.actualizar_stats)

    def cambiar_estado(self, nuevo_estado, mensaje=None):
        def actualizar():
            self.estado = nuevo_estado
            color, brillo, etiqueta = COLORES[nuevo_estado]
            self.lbl_estado.config(text=etiqueta, fg=color)
            self.frame_borde.config(highlightbackground=brillo)
            if mensaje is not None:
                self.lbl_texto.config(text=mensaje)
        self.root.after(0, actualizar)

    def animar(self):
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
        else:  # hablando
            self.fase += 0.28
            pulso = abs(math.sin(self.fase)) * 12
            r_base = 60 + pulso
            vel_giro = 60

        # 1. Marcas radiales tipo radar
        r_ticks = r_base + 30
        ang_base_ticks = -self.fase * 15
        for i in range(12):
            ang = math.radians(ang_base_ticks + i * 30)
            x1 = cx + math.cos(ang) * (r_ticks - 5)
            y1 = cy + math.sin(ang) * (r_ticks - 5)
            x2 = cx + math.cos(ang) * (r_ticks + 2)
            y2 = cy + math.sin(ang) * (r_ticks + 2)
            self.canvas.create_line(x1, y1, x2, y2, fill=brillo, width=2)

        # 2. Halo exterior (glow)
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

        # 3. Arcos giratorios segmentados
        angulo = (self.fase * vel_giro) % 360
        for offset, ext, grosor in ((0, 80, 3), (120, 60, 2), (240, 80, 3)):
            self.canvas.create_arc(
                cx - r_base - 15, cy - r_base - 15,
                cx + r_base + 15, cy + r_base + 15,
                start=angulo + offset, extent=ext, style="arc",
                outline=color, width=grosor
            )

        # 4. Anillo principal
        self.canvas.create_oval(
            cx - r_base, cy - r_base,
            cx + r_base, cy + r_base,
            outline=color, width=2
        )

        # 5. Núcleo con doble capa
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

        # 6. Barras del ecualizador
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

        self.root.after(33, self.animar)

    def hablar(self, texto):
        self.cambiar_estado("hablando", texto)
        try:
            self.engine.say(texto)
            self.engine.runAndWait()
        except Exception:
            pass

    def escuchar(self, fs=16000):
        self.chunks_audio = []
        self.grabando = True
        self.cambiar_estado("escuchando", "Escuchando... (Presiona F8 para terminar)")

        def callback(indata, frames, time_info, status):
            if self.grabando:
                self.chunks_audio.append(indata.copy())

        with sd.InputStream(samplerate=fs, channels=1, dtype='int16', callback=callback):
            while self.grabando:
                sd.sleep(50)

        if not self.chunks_audio:
            return ""

        self.cambiar_estado("pensando", "Transcribiendo tu voz...")
        audio = np.concatenate(self.chunks_audio, axis=0)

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
                texto = r.recognize_google(audio_data, language="es-CO")
                return texto
            except sr.UnknownValueError:
                self.hablar("No alcancé a entenderte, Guille.")
            except sr.RequestError:
                self.hablar("Sin conexión para transcribir.")
        return ""

    def consultar_ia(self, pregunta):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=pregunta,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.7,
                ),
            )
            return response.text.strip()
        except Exception as e:
            print(f"Error API: {e}")
            return "Tuve un problema conectando con la nube."

    def ejecutar_comando(self, comando_original):
        if not comando_original:
            return

        comando = comando_original.lower()
        self.cambiar_estado("pensando", f"Tú: \"{comando_original}\"")

        if "hora" in comando:
            hora = datetime.datetime.now().strftime("%I:%M %p")
            self.hablar(f"Son las {hora}")

        elif "estado" in comando or "rendimiento" in comando or "recursos" in comando:
            cpu = psutil.cpu_percent(interval=0.5)
            ram = psutil.virtual_memory().percent
            self.hablar(f"Procesador al {cpu} por ciento y memoria RAM al {ram} por ciento.")

        elif "obs" in comando:
            self.hablar("Abriendo OBS Studio.")
            obs_path = r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"
            if os.path.exists(obs_path):
                subprocess.Popen([obs_path], cwd=os.path.dirname(obs_path))
            else:
                self.hablar("No encontré la ruta de OBS.")

        elif "fortnite" in comando:
            self.hablar("Lanzando Fortnite.")
            os.system("start com.epicgames.launcher://apps/fn%3A4fe75bbc5a674f4f9b356b5c90567da5%3AFortnite?action=launch&silent=true")

        elif "estudio" in comando or "estudiar" in comando:
            self.hablar("Activando modo estudio.")
            os.system("code")
            os.system("start https://www.youtube.com")

        elif "youtube" in comando:
            self.hablar("Abriendo YouTube.")
            os.system("start https://www.youtube.com")

        elif "apágate" in comando or "cerrar asistente" in comando or "descansa" in comando:
            self.hablar("Me desconecto. Nos vemos.")
            os._exit(0)

        else:
            respuesta = self.consultar_ia(comando_original)
            self.hablar(respuesta)

    def ciclo_asistente(self):
        try:
            comando = self.escuchar()
            self.ejecutar_comando(comando)
        finally:
            self.ocupado = False
            self.grabando = False
            self.cambiar_estado("reposo")

    def lanzar_activacion(self):
        if self.grabando:
            self.grabando = False
            return

        if self.estado == "hablando":
            try:
                self.engine.stop()
            except Exception:
                pass
            return

        if not self.ocupado:
            self.ocupado = True
            threading.Thread(target=self.ciclo_asistente, daemon=True).start()

if __name__ == "__main__":
    root = tk.Tk()
    app = NovaApp(root)
    root.mainloop()