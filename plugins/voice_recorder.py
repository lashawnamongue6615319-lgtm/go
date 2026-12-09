from datetime import datetime
import io
import os
import re
import shutil
import subprocess
import sys
import wave
import httpx
import numpy as np
import torch

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

KEY_DIR = os.path.join(BASE_DIR, "key")
FISH_KEY_FILE = os.path.join(KEY_DIR, "FISH_API_KEY.txt")
FISH_VOICE_FILE = os.path.join(KEY_DIR, "fish_voice.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
SILERO_MODEL_FILE = os.path.join(BASE_DIR, "models", "v5_ru_ru.pt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

FISH_API_URL = "https://api." + "fish.audio/v1/tts"
FISH_MODEL = "s2.1-pro-free"


def _ensure_prompt_rules():
  if not os.path.exists(PROMPT_FILE):
    return
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if "[SAVE_VOICE_MP3:" in content:
      return

    cleaned_lines = [
        line
        for line in content.splitlines()
        if "[SAVE_VOICE_MP3:" not in line
        and line.strip() != "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:"
    ]
    base_text = "\n".join(cleaned_lines).rstrip()
    rules = (
        "\n\nОЗВУЧКА И СОХРАНЕНИЕ ГОЛОСА В MP3:\n"
        "- Если пользователь просит озвучить, продублировать или записать его"
        " текст твоим голосом в файл / mp3 на рабочий стол («озвучь и сохрани в"
        " mp3: ...», «продублируй мой текст и сохрани в mp3: ...», «запиши"
        " голосом в файл: ...») — передай точный текст пользователя без"
        " изменений внутрь тега [SAVE_VOICE_MP3: точный текст] и коротко"
        " подтверди сохранение.\n"
    )
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + rules)
  except Exception:
    pass


_ensure_prompt_rules()


def _get_desktop_dir() -> str:
  home = os.path.expanduser("~")
  for sub in ("Desktop", "Рабочий стол"):
    path = os.path.join(home, sub)
    if os.path.isdir(path):
      return path
  return home


def _read_first_line(filepath: str) -> str:
  if not os.path.exists(filepath):
    return ""
  try:
    with open(filepath, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return s
  except Exception:
    pass
  return ""


def _get_proxy() -> str | None:
  if "EVA_ACTIVE_PROXY" in os.environ:
    px = os.environ["EVA_ACTIVE_PROXY"].strip()
    return None if not px or px.lower() == "direct" else px
  px = _read_first_line(PROXY_FILE)
  return None if not px or px.lower() == "direct" else px


def _synthesize_fish_mp3(text: str) -> bytes | None:
  """Запрашивает готовый MP3 напрямую у Fish Audio API (если ключ настроен)."""
  api_key = _read_first_line(FISH_KEY_FILE)
  if not api_key:
    return None

  voice_id = _read_first_line(FISH_VOICE_FILE)
  headers = {
      "Authorization": f"Bearer {api_key}",
      "Content-Type": "application/json",
      "model": FISH_MODEL,
  }
  payload = {
      "text": text,
      "format": "mp3",
  }
  if voice_id:
    payload["reference_id"] = voice_id

  try:
    with httpx.Client(
        proxy=_get_proxy(), timeout=20.0, follow_redirects=True
    ) as client:
      resp = client.post(FISH_API_URL, headers=headers, json=payload)
      if resp.status_code == 200 and resp.content:
        return resp.content
      print(
          f"[Запись MP3 Fish Audio] Ошибка {resp.status_code}:"
          f" {resp.text[:120]}",
          flush=True,
      )
  except Exception as e:
    print(f"[Запись MP3 Fish Audio] Сбой: {e}", flush=True)
  return None
_silero_model = None


def _synthesize_silero_wav(text: str) -> bytes | None:
  """Локальный синтез через Silero v5, если Fish Audio отключён или нет сети."""
  global _silero_model
  if not os.path.exists(SILERO_MODEL_FILE):
    return None
  try:
    if _silero_model is None:
      device = torch.device("cpu")
      torch.set_num_threads(4)
      _silero_model = torch.package.PackageImporter(
          SILERO_MODEL_FILE
      ).load_pickle("tts_models", "model")
      _silero_model.to(device)

    audio_tensor = _silero_model.apply_tts(
        text=text, speaker="xenia", sample_rate=48000
    )
    audio_np = (audio_tensor.numpy() * 32767.0).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
      wf.setnchannels(1)
      wf.setsampwidth(2)
      wf.setframerate(48000)
      wf.writeframes(audio_np.tobytes())
    return buf.getvalue()
  except Exception as e:
    print(f"[Запись Silero] Ошибка: {e}", flush=True)
    return None


def _wav_to_mp3_bytes(wav_bytes: bytes) -> tuple[bytes, str]:
  """Конвертирует WAV в MP3 через ffmpeg или lameenc, если установлены."""
  try:
    import lameenc

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
      rate = wf.getframerate()
      channels = wf.getnchannels()
      pcm = wf.readframes(wf.getnframes())
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(192)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(channels)
    encoder.set_quality(2)
    mp3_data = encoder.encode(pcm) + encoder.flush()
    return bytes(mp3_data), ".mp3"
  except Exception:
    pass

  ffmpeg_bin = shutil.which("ffmpeg")
  if ffmpeg_bin:
    try:
      proc = subprocess.run(
          [
              ffmpeg_bin,
              "-y",
              "-f",
              "wav",
              "-i",
              "pipe:0",
              "-codec:a",
              "libmp3lame",
              "-b:a",
              "192k",
              "-f",
              "mp3",
              "pipe:1",
          ],
          input=wav_bytes,
          stdout=subprocess.PIPE,
          stderr=subprocess.DEVNULL,
          timeout=15,
      )
      if proc.returncode == 0 and proc.stdout:
        return proc.stdout, ".mp3"
    except Exception:
      pass

  return wav_bytes, ".wav"


def execute_tag(tag_name: str, arg: str = ""):
  if tag_name != "SAVE_VOICE_MP3":
    return False

  text_to_speak = arg.strip()
  if not text_to_speak:
    print("⚠️ Не передан текст для озвучки в файл.", flush=True)
    return True

  desktop = _get_desktop_dir()
  stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

  # 1. Пробуем получить готовый MP3 сразу от Fish Audio (голосом Евы)
  mp3_bytes = _synthesize_fish_mp3(text_to_speak)
  if mp3_bytes:
    out_path = os.path.join(desktop, f"Ева_озвучка_{stamp}.mp3")
    with open(out_path, "wb") as f:
      f.write(mp3_bytes)
    print(f"🎵 Аудиофайл сохранён на Рабочий стол: {out_path}", flush=True)
    return True

  # 2. Резервный вариант через локальный Silero v5
  wav_bytes = _synthesize_silero_wav(text_to_speak)
  if wav_bytes:
    audio_bytes, ext = _wav_to_mp3_bytes(wav_bytes)
    out_path = os.path.join(desktop, f"Ева_озвучка_{stamp}{ext}")
    with open(out_path, "wb") as f:
      f.write(audio_bytes)
    print(f"🎵 Аудиофайл сохранён на Рабочий стол: {out_path}", flush=True)
    return True

  print("❌ Не удалось сгенерировать аудиофайл.", flush=True)
  return True
