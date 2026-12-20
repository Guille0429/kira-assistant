import os
import datetime
import subprocess
import io
import wave
import sounddevice as sd
import speech_recognition as sr
import pyttsx3
import keyboard
import psutil
from dotenv import load_dotenv
from google import genai
from google.genai import types

# --- Cargar clave desde .env ---
load_dotenv()
api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    raise ValueError("No se encontró GEMINI_API_KEY en el archivo .env")

client = genai.Client(api_key=api_key)

# --- Personalidad de Nova (para respuestas cortas y habladas) ---
SYSTEM_PROMPT = (
    "Eres Nova, el asistente personal de voz de Guille. "
    "Responde siempre en español de forma natural, cercana, directa y breve "
    "(máximo 2 o 3 oraciones cortas). No uses asteriscos, emojis ni formato Markdown "
    "porque tu respuesta se va a leer en voz alta."
)

# --- Configuración de la voz (Offline, 0% GPU) ---
engine = pyttsx3.init()
engine.setProperty('rate', 165)

for voice in engine.getProperty('voices'):
    if "spanish" in voice.name.lower() or "es-" in voice.id.lower() or "helena" in voice.name.lower():
        engine.setProperty('voice', voice.id)
        break

def hablar(texto):
    print(f"✨ Nova: {texto}")
    engine.say(texto)
    engine.runAndWait()

def escuchar(duracion=5, fs=16000):
    print("🎤 Escuchando... (habla ahora)")
    audio = sd.rec(int(duracion * fs), samplerate=fs, channels=1, dtype='int16')
    sd.wait()
    print("⏳ Procesando...")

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
            print(f"🗣️ Tú dijiste: {texto}")
            return texto
        except sr.UnknownValueError:
            hablar("No alcancé a entenderte, Guille.")
        except sr.RequestError:
            hablar("No tengo conexión para transcribir tu voz.")
    return ""

def consultar_ia(pregunta):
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
        print(f"⚠️ Error de API: {e}")
        return "Tuve un problema conectando con la nube. Revisa tu clave o conexión."

def ejecutar_comando(comando_original):
    if not comando_original:
        return

    comando = comando_original.lower()

    # --- Comandos rápidos locales (0 latencia) ---
    if "hora" in comando:
        hora = datetime.datetime.now().strftime("%I:%M %p")
        hablar(f"Son las {hora}")

    elif "estado" in comando or "rendimiento" in comando or "recursos" in comando:
        cpu = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory().percent
        hablar(f"El procesador está al {cpu} por ciento y la memoria RAM al {ram} por ciento.")

    elif "obs" in comando:
        hablar("Abriendo OBS Studio.")
        obs_path = r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"
        if os.path.exists(obs_path):
            subprocess.Popen([obs_path], cwd=os.path.dirname(obs_path))
        else:
            hablar("No encontré la ruta de OBS, revísala en el código.")

    elif "fortnite" in comando:
        hablar("Lanzando Fortnite.")
        os.system("start com.epicgames.launcher://apps/fn%3A4fe75bbc5a674f4f9b356b5c90567da5%3AFortnite?action=launch&silent=true")

    elif "estudio" in comando or "estudiar" in comando:
        hablar("Activando modo estudio. Abriendo VS Code y YouTube.")
        os.system("code")
        os.system("start https://www.youtube.com")

    elif "youtube" in comando:
        hablar("Abriendo YouTube.")
        os.system("start https://www.youtube.com")

    elif "apágate" in comando or "cerrar asistente" in comando or "descansa" in comando:
        hablar("Entendido, me desconecto. Nos vemos.")
        os._exit(0)

    # --- Todo lo demás lo resuelve la IA en la nube ---
    else:
        respuesta = consultar_ia(comando_original)
        hablar(respuesta)

def activar_asistente():
    comando = escuchar()
    ejecutar_comando(comando)

# --- Bucle principal (Uso de CPU ~0%, GPU 0%) ---
TECLA_ACTIVACION = "f8"
print(f"✅ Nova con IA lista. Presiona [{TECLA_ACTIVACION.upper()}] cuando quieras hablarme.")
hablar("Hola Guille, Nova en línea y conectada. Presiona F8 cuando me necesites.")

keyboard.add_hotkey(TECLA_ACTIVACION, activar_asistente)
keyboard.wait()