import os
import math
import time
import asyncio
import threading
import datetime
import io
import wave
import urllib.request
from collections import deque
import tkinter as tk
import numpy as np
import sounddevice as sd
import speech_recognition as sr
import keyboard
import psutil
import edge_tts
import pygame

from kira_core import KiraBrain

VOZ_NEURAL = "es-MX-DaliaNeural"
GANANCIA_VOZ = 3.4
UMBRAL_MINIMO = 60

pygame.mixer.init()

COLORES = {
    "reposo": ("#00e5ff", "#0c4a6e", "EN ESPERA  •  DI 'KIRA'"),
    "escuchando": ("#ff2e63", "#881337", "ESCUCHANDO..."),
    "pensando": ("#ffb703", "#78350f", "PROCESANDO..."),
    "hablando": ("#00f59b", "#065f46", "HABLANDO..."),
    "speedtest": ("#38bdf8", "#0284c7", "TEST DE VELOCIDAD"),
}
BG_COLOR = "#060913"


class KiraApp:
    def __init__(self, root):
        self.root = root
        self.brain = KiraBrain()
        self.voz_lock = threading.Lock()
        self.detener_voz = False
        self.umbral_mic = 110
        self.estado = "reposo"
        self.ocupado = False
        self.visible = True
        self.escucha_activa = True
        self.fase = 0.0
        self.ultima_fue_pregunta = False

        # Velocímetro en el aura
        self.speedtest_activo = False
        self.speedtest_valor = 0.0
        self.speedtest_fase = ""
        self.speedtest_ping = 0
        self.speedtest_down = 0.0
        self.speedtest_up = 0.0

        self.root.title("KIRA")
        self.root.geometry("340x420")
        self.root.configure(bg=BG_COLOR)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.94)

        self.frame = tk.Frame(root, bg=BG_COLOR, highlightbackground="#0c4a6e", highlightthickness=1)
        self.frame.pack(fill="both", expand=True, padx=1, pady=1)

        top = tk.Frame(self.frame, bg=BG_COLOR)
        top.pack(fill="x", padx=12, pady=(10, 0))
        self.lbl_stats = tk.Label(top, text="CPU --% | RAM --%", font=("Consolas", 8), fg="#475569", bg=BG_COLOR)
        self.lbl_stats.pack(side="left")

        btn_x = tk.Label(top, text="×", font=("Segoe UI", 14, "bold"), fg="#475569", bg=BG_COLOR, cursor="hand2")
        btn_x.pack(side="right")
        btn_x.bind("<Button-1>", lambda e: self.cerrar())

        btn_min = tk.Label(top, text="—", font=("Segoe UI", 11, "bold"), fg="#475569", bg=BG_COLOR, cursor="hand2")
        btn_min.pack(side="right", padx=(0, 8))
        btn_min.bind("<Button-1>", lambda e: self.alternar_visibilidad())

        tk.Label(self.frame, text="K  I  R  A", font=("Segoe UI", 15, "bold"), fg="#f1f5f9", bg=BG_COLOR).pack(pady=(2, 0))

        self.canvas = tk.Canvas(self.frame, width=280, height=240, bg=BG_COLOR, highlightthickness=0)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", lambda e: self.activar_manual())

        self.lbl_estado = tk.Label(self.frame, text=COLORES["reposo"][2], font=("Consolas", 9, "bold"), fg="#00e5ff", bg=BG_COLOR)
        self.lbl_estado.pack(pady=(0, 4))

        self.lbl_texto = tk.Label(
            self.frame, text="Iniciando sistemas...", font=("Segoe UI", 9),
            fg="#94a3b8", bg=BG_COLOR, wraplength=290, justify="center", height=3
        )
        self.lbl_texto.pack(pady=(0, 10))

        for w in (self.frame, top, self.lbl_stats, self.lbl_estado, self.lbl_texto):
            w.bind("<Button-1>", self._start_drag)
            w.bind("<B1-Motion>", self._drag)

        keyboard.add_hotkey("f8", self.activar_manual)
        keyboard.add_hotkey("f9", self.alternar_visibilidad)

        self.animar()
        self.actualizar_stats()
        threading.Thread(target=self._arranque, daemon=True).start()

    def _start_drag(self, e):
        self._ox, self._oy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._ox}+{e.y_root - self._oy}")

    def cerrar(self):
        self.escucha_activa = False
        try: keyboard.unhook_all()
        except Exception: pass
        try: pygame.mixer.quit()
        except Exception: pass
        os._exit(0)

    def alternar_visibilidad(self, mostrar=None):
        def _do():
            self.visible = (not self.visible) if mostrar is None else mostrar
            self.root.deiconify() if self.visible else self.root.withdraw()
        self.root.after(0, _do)

    def actualizar_stats(self):
        if self.visible:
            self.lbl_stats.config(text=f"CPU {psutil.cpu_percent():4.1f}% | RAM {psutil.virtual_memory().percent:4.1f}%")
        self.root.after(2000, self.actualizar_stats)

    def cambiar_estado(self, est, msg=None):
        def _do():
            self.estado = est
            c, b, etq = COLORES[est]
            self.lbl_estado.config(text=etq, fg=c)
            self.frame.config(highlightbackground=b)
            if msg is not None:
                self.lbl_texto.config(text=msg)
        self.root.after(0, _do)

    def animar(self):
        if self.visible:
            self.canvas.delete("all")
            if self.estado == "speedtest":
                cx, cy, r = 140, 125, 80
                prog = min(max(self.speedtest_valor / 150.0, 0.0), 1.0)
                self.canvas.create_arc(cx-r, cy-r, cx+r, cy+r, start=210, extent=-240, style="arc", outline="#1e293b", width=12)
                col = "#ffb703" if self.speedtest_fase == "PING" else ("#00f59b" if self.speedtest_fase == "BAJADA" else "#00e5ff")
                if prog > 0:
                    self.canvas.create_arc(cx-r, cy-r, cx+r, cy+r, start=210, extent=-240*prog, style="arc", outline=col, width=12)
                ang = math.radians(210 - 240*prog)
                self.canvas.create_line(cx, cy, cx + math.cos(ang)*(r-14), cy - math.sin(ang)*(r-14), fill="#f8fafc", width=3)
                txt = f"{self.speedtest_ping} ms" if self.speedtest_fase == "PING" else f"{self.speedtest_valor:.1f}"
                self.canvas.create_text(cx, cy+34, text=txt, fill="#f8fafc", font=("Consolas", 18, "bold"))
                self.canvas.create_text(cx, cy+54, text=self.speedtest_fase, fill=col, font=("Consolas", 8, "bold"))
                self.root.after(40, self.animar)
                return

            cx, cy = 140, 120
            c, b, _ = COLORES[self.estado]
            self.fase += {"reposo": 0.05, "escuchando": 0.2, "pensando": 0.16, "hablando": 0.28}[self.estado]
            r = 58 + math.sin(self.fase) * (4 if self.estado == "reposo" else 10)
            self.canvas.create_oval(cx-r-10, cy-r-10, cx+r+10, cy+r+10, outline=b, width=3)
            ang = (self.fase * 50) % 360
            for off in (0, 120, 240):
                self.canvas.create_arc(cx-r-16, cy-r-16, cx+r+16, cy+r+16, start=ang+off, extent=70, style="arc", outline=c, width=3)
            self.canvas.create_oval(cx-r, cy-r, cx+r, cy+r, outline=c, width=2)
            self.canvas.create_oval(cx-r*0.4, cy-r*0.4, cx+r*0.4, cy+r*0.4, fill=c, outline="")
        self.root.after(40, self.animar)

    def _arranque(self):
        self.cambiar_estado("pensando", "Calibrando micrófono...")
        try:
            g = sd.rec(16000, samplerate=16000, channels=1, dtype='int16')
            sd.wait()
            self.umbral_mic = max(UMBRAL_MINIMO, int(np.abs(g).mean() * 1.55 + 15))
        except Exception:
            pass
        h = datetime.datetime.now().hour
        saludo = "Buenos días" if 5 <= h < 12 else ("Buenas tardes" if 12 <= h < 19 else "Buenas noches")
        if self.brain.hay_internet():
            self.hablar(f"{saludo}. Sistemas en línea y lista. ¿En qué te ayudo hoy?", volver=False)
            threading.Thread(target=self._bucle_escucha, daemon=True).start()
            self._sesion(orden="", ya_saludo=True)
        else:
            self.hablar(f"{saludo}. Sistemas en línea, pero sin internet.")
            threading.Thread(target=self._bucle_escucha, daemon=True).start()

    async def _tts_ram(self, texto):
        h = datetime.datetime.now().hour
        rate = "-2%" if (h >= 22 or h < 6) else "+6%"
        communicate = edge_tts.Communicate(texto, VOZ_NEURAL, rate=rate)
        buf = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        buf.seek(0)
        return buf

    def hablar(self, texto, volver=True):
        if not texto:
            return
        self.ultima_fue_pregunta = texto.strip().endswith("?")
        self.cambiar_estado("hablando", texto)
        self.detener_voz = False
        with self.voz_lock:
            audio_buf = None
            try:
                if pygame.mixer.music.get_busy():
                    pygame.mixer.music.stop()
                pygame.mixer.music.unload()
                audio_buf = asyncio.run(self._tts_ram(texto))
                pygame.mixer.music.load(audio_buf, "mp3")
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy() and not self.detener_voz:
                    time.sleep(0.03)
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
            finally:
                if audio_buf is not None:
                    audio_buf.close()
                if volver and not self.ocupado:
                    self.cambiar_estado("reposo", "Di 'Kira' o presiona F8.")

    def _grabar(self, max_seg=5, corte=0.45):
        bloque = 960
        pre, chunks = deque(maxlen=6), []
        hablo, sil = False, 0
        with sd.InputStream(samplerate=16000, channels=1, dtype='int16', blocksize=bloque) as s:
            for _ in range(int(max_seg / 0.06)):
                if not self.escucha_activa:
                    return None
                d, _ = s.read(bloque)
                if np.abs(d).mean() > self.umbral_mic:
                    if not hablo:
                        hablo = True
                        chunks.extend(list(pre))
                    sil = 0
                    chunks.append(d.copy())
                elif hablo:
                    chunks.append(d.copy())
                    sil += 1
                    if sil >= int(corte / 0.06):
                        break
                else:
                    pre.append(d.copy())
        if not hablo:
            return None
        return np.clip(np.concatenate(chunks).astype(np.float32) * GANANCIA_VOZ, -32768, 32767).astype(np.int16)

    def _transcribir(self, audio):
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(audio.tobytes())
        buf.seek(0)
        r = sr.Recognizer()
        with sr.AudioFile(buf) as src:
            try:
                return r.recognize_google(r.record(src), language="es-CO")
            except Exception:
                return ""

    def _bucle_escucha(self):
        claves = ("kira", "quira", "kiera", "cira", "tira", "gira", "sira")
        while self.escucha_activa:
            if self.ocupado or self.speedtest_activo:
                sd.sleep(100); continue
            a = self._grabar(max_seg=4, corte=0.42)
            if a is None:
                continue
            t = self._transcribir(a).lower()
            clave = next((c for c in claves if c in t), None)
            if clave:
                orden = t.split(clave, 1)[1].strip(" ,.!?")
                self._sesion(orden)

    def activar_manual(self):
        if self.estado == "hablando":
            self.detener_voz = True
            return
        if not self.ocupado and not self.speedtest_activo:
            threading.Thread(target=self._sesion, args=("",), daemon=True).start()

    def _sesion(self, orden="", ya_saludo=False):
        self.ocupado = True
        try:
            if not orden and not ya_saludo:
                self.alternar_visibilidad(True)
                self.hablar("Te escucho, ¿qué necesitas?", volver=False)
            while self.escucha_activa:
                if not orden:
                    self.cambiar_estado("escuchando", "Espero tu respuesta..." if self.ultima_fue_pregunta else "Te escucho...")
                    a = self._grabar(max_seg=12 if self.ultima_fue_pregunta else 6, corte=0.45)
                    if a is None:
                        break
                    self.cambiar_estado("pensando", "Entendiendo...")
                    orden = self._transcribir(a)
                    if not orden:
                        break
                low = orden.lower()
                if any(p in low for p in ("chao", "adiós", "adios", "gracias", "nada más")):
                    self.hablar("Con gusto, aquí estoy.", volver=False)
                    break
                if any(p in low for p in ("escóndete", "ocúltate", "minimiza", "no estorbes")):
                    self.hablar("Me oculto.", volver=False)
                    self.alternar_visibilidad(False)
                    break
                if any(p in low for p in ("mide el internet", "velocidad de internet", "test de velocidad", "speedtest")):
                    self._speedtest()
                    break
                resp = self.brain.preguntar(orden)
                self.hablar(resp, volver=False)
                orden = ""
        finally:
            self.ocupado = False
            self.ultima_fue_pregunta = False
            if not self.speedtest_activo:
                self.cambiar_estado("reposo")

    def _speedtest(self):
        self.speedtest_activo = True
        self.hablar("Iniciando velocímetro.", volver=False)

        def run():
            try:
                self.speedtest_fase, self.speedtest_valor = "PING", 0.0
                self.cambiar_estado("speedtest", "Midiendo ping...")
                t0 = time.perf_counter()
                with urllib.request.urlopen(urllib.request.Request("https://speed.cloudflare.com/__down?bytes=0", headers={"User-Agent": "Kira"}), timeout=5) as r:
                    r.read()
                self.speedtest_ping = int((time.perf_counter() - t0) * 1000)

                self.speedtest_fase = "BAJADA"
                tot, t1 = 0, time.perf_counter()
                with urllib.request.urlopen(urllib.request.Request("https://speed.cloudflare.com/__down?bytes=15000000", headers={"User-Agent": "Kira"}), timeout=15) as r:
                    while (ch := r.read(131072)):
                        tot += len(ch)
                        self.speedtest_valor = (tot * 8) / (max(time.perf_counter() - t1, 0.05) * 1e6)
                        self.cambiar_estado("speedtest", f"Ping {self.speedtest_ping} ms | ↓ {self.speedtest_valor:.1f} Mbps")
                self.speedtest_down = self.speedtest_valor

                self.speedtest_fase = "SUBIDA"
                data, t2 = b"0" * 4_000_000, time.perf_counter()
                with urllib.request.urlopen(urllib.request.Request("https://speed.cloudflare.com/__up", data=data, method="POST", headers={"User-Agent": "Kira", "Content-Type": "application/octet-stream"}), timeout=15) as r:
                    r.read()
                self.speedtest_up = (len(data) * 8) / (max(time.perf_counter() - t2, 0.05) * 1e6)
                self.speedtest_valor = self.speedtest_up
                self.speedtest_fase = "LISTO"
                self.cambiar_estado("speedtest", f"↓ {self.speedtest_down:.1f} | ↑ {self.speedtest_up:.1f} Mbps | {self.speedtest_ping} ms")
                time.sleep(2)
                self.hablar(f"Ping {self.speedtest_ping} milisegundos, {self.speedtest_down:.1f} megas de bajada y {self.speedtest_up:.1f} de subida.")
            except Exception:
                self.hablar("No pude medir la velocidad.")
            finally:
                self.speedtest_activo = False
                self.cambiar_estado("reposo")

        threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    root = tk.Tk()
    KiraApp(root)
    root.mainloop()