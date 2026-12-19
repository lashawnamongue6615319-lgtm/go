import asyncio
import ctypes
import os
import queue
import re
import sys
import threading
import time
import webbrowser
import httpx
import sounddevice as sd

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

KEY_DIR = os.path.join(BASE_DIR, "key")
os.makedirs(KEY_DIR, exist_ok=True)

FISH_KEY_FILE = os.path.join(KEY_DIR, "FISH_API_KEY.txt")
FISH_VOICE_FILE = os.path.join(KEY_DIR, "fish_voice.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

FISH_HOME_URL = "https://fish." + "audio/"
FISH_API_URL = "https://api." + "fish.audio/v1/tts"
FISH_MODEL = "s3-pro-free"
SAMPLE_RATE = 24000

SKILL_HELP = (
    "ГОЛОС И ОЗВУЧКА",
    [
        "• Смени голос / Поменяй голос — применить скопированный голос",
        "• Замолчи / Тихо — мгновенно остановить речь",
    ],
)


def _ensure_prompt_rules():
  for _ in range(40):
    if os.path.exists(PROMPT_FILE):
      break
    time.sleep(0.5)
  if not os.path.exists(PROMPT_FILE):
    return
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if "FISH_V5_S3PRO" in content:
      return

    cleaned_lines = []
    skip_block = False
    for line in content.splitlines():
      if line.strip() in (
          "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:",
          "ГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ):",
      ):
        skip_block = True
        continue
      if skip_block and line.startswith("- "):
        continue
      skip_block = False
      if any(
          tag in line
          for tag in (
              "[FISH_VOICE]",
              "[FISH_HELP]",
              "[FISH_TTS_ON]",
              "[FISH_TTS_OFF]",
          )
      ):
        continue
      cleaned_lines.append(line)

    base_text = "\n".join(cleaned_lines).rstrip()
    base_text += (
        "\n\nГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!-- FISH_V5_S3PRO"
        " -->\n- При любой просьбе или вопросе о смене, установке или настройке"
        " голоса озвучки, а также при подтверждении готовности ключа или"
        " идентификатора голоса выведи СТРОГО ТОЛЬКО тег [FISH_VOICE] без"
        " единого слова от себя."
    )

    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + "\n")
  except Exception:
    pass


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def _load_saved_voice() -> str:
  if os.path.exists(FISH_VOICE_FILE):
    try:
      with open(FISH_VOICE_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()
    except Exception:
      pass
  return ""


def _save_voice(voice_id: str):
  try:
    with open(FISH_VOICE_FILE, "w", encoding="utf-8") as f:
      f.write(voice_id.strip())
  except Exception:
    pass


def _load_fish_keys() -> list:
  keys = []
  if os.path.exists(FISH_KEY_FILE):
    try:
      with open(FISH_KEY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#") and s not in keys:
            keys.append(s)
    except Exception:
      pass
  return keys


def _save_fish_key(api_key: str):
  key = api_key.strip()
  if not key:
    return
  existing = _load_fish_keys()
  if key in existing:
    existing.remove(key)
  existing.insert(0, key)
  try:
    with open(FISH_KEY_FILE, "w", encoding="utf-8") as f:
      f.write("\n".join(existing) + "\n")
  except Exception:
    pass
def _load_proxy() -> str:
  if not os.path.exists(PROXY_FILE):
    return ""
  try:
    with open(PROXY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return s
  except Exception:
    pass
  return ""


def _get_clipboard() -> str:
  try:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if not user32.OpenClipboard(0):
      return ""
    try:
      handle = user32.GetClipboardData(13)
      if not handle:
        return ""
      ptr = kernel32.GlobalLock(handle)
      if not ptr:
        return ""
      try:
        return ctypes.wstring_at(ptr) or ""
      finally:
        kernel32.GlobalUnlock(handle)
    finally:
      user32.CloseClipboard()
  except Exception:
    return ""


_speak_queue = queue.Queue()
_stop_event = threading.Event()
_is_speaking = threading.Event()
_worker_started = False
_worker_lock = threading.Lock()
_http_client = None
_http_proxy_used = None
_client_lock = threading.Lock()
_current_key_idx = 0


def _get_http_client() -> httpx.Client:
  global _http_client, _http_proxy_used
  proxy = _load_proxy()
  with _client_lock:
    if _http_client is None or _http_proxy_used != proxy:
      if _http_client is not None:
        try:
          _http_client.close()
        except Exception:
          pass
      _http_proxy_used = proxy
      _http_client = httpx.Client(
          proxy=proxy if proxy else None,
          timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0),
          http2=False,
      )
    return _http_client


def _reset_http_client():
  global _http_client
  with _client_lock:
    if _http_client is not None:
      try:
        _http_client.close()
      except Exception:
        pass
      _http_client = None


def _prepare_russian_text(text: str) -> str:
  text = re.sub(r"^(\[[a-zA-Z\s]+\])\s*", r"\1 ... ", text.strip())
  replacements = {
      r"\bщас\b": "сейчас",
      r"\bЩас\b": "Сейчас",
      r"\bтвою ж\b": "твою же",
      r"\bТвою ж\b": "Твою же",
      r"\bчё\b": "что",
      r"\bЧё\b": "Что",
      r"\bче\b": "что",
      r"\bЧе\b": "Что",
      r"\bваще\b": "вообще",
      r"\bВаще\b": "Вообще",
      r"\bща\b": "сейчас",
  }
  for pattern, repl in replacements.items():
    text = re.sub(pattern, repl, text)
  return text


def _clean_text_for_fish(text: str) -> str:
  text = re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", text)
  text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
  text = re.sub(r"[*#`_~]", "", text)
  text = re.sub(r"\s+", " ", text).strip()
  return _prepare_russian_text(text)


def _clean_text_for_chat(text: str) -> str:
  text = re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", text)
  text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
  text = re.sub(r"[*#`_~]", "", text)
  text = re.sub(r"\[[^\]]+\]", "", text)
  text = re.sub(r"</?[a-zA-Z_]+>", "", text)
  text = re.sub(r"\s+", " ", text).strip()
  return text


def _split_sentences(text: str) -> list:
  if len(text) <= 450:
    return [text]
  parts = re.split(r"(?<=[.!?…])\s+", text)
  chunks = []
  buf = ""
  for p in parts:
    p = p.strip()
    if not p:
      continue
    if len(buf) + len(p) < 350:
      buf = f"{buf} {p}".strip()
    else:
      if buf:
        chunks.append(buf)
      buf = p
  if buf:
    chunks.append(buf)
  return chunks if chunks else [text]


def _stream_sentence_fish(sentence: str, keys: list, voice_id: str) -> bool:
  global _current_key_idx
  total_keys = len(keys)
  payload = {
      "text": sentence,
      "format": "pcm",
      "sample_rate": SAMPLE_RATE,
      "latency": "normal",
      "temperature": 0.85,
      "top_p": 0.85,
  }
  if voice_id:
    payload["reference_id"] = voice_id

  for offset in range(total_keys):
    if _stop_event.is_set():
      return False
    idx = (_current_key_idx + offset) % total_keys
    api_key = keys[idx]
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": FISH_MODEL,
    }
    for attempt in range(2):
      if _stop_event.is_set():
        return False
      client = _get_http_client()
      try:
        with client.stream(
            "POST", FISH_API_URL, headers=headers, json=payload
        ) as resp:
          if resp.status_code == 200:
            with sd.RawOutputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=4096,
                latency="high",
            ) as stream:
              leftover = b""
              for chunk in resp.iter_bytes(chunk_size=4096):
                if _stop_event.is_set():
                  break
                if not chunk:
                  continue
                data = leftover + chunk
                even_len = len(data) - (len(data) % 2)
                if even_len > 0:
                  stream.write(data[:even_len])
                leftover = data[even_len:]
              if not _stop_event.is_set():
                time.sleep(0.22)
                stream.stop()
            _current_key_idx = idx
            return True

          err_body = resp.read().decode("utf-8", errors="ignore")[:150]
          print(f"[Fish TTS HTTP {resp.status_code}]: {err_body}")
          if resp.status_code in (401, 402, 403, 429):
            break
          if attempt == 0:
            _reset_http_client()
      except Exception as e:
        print(f"[Fish TTS Stream Error]: {e}")
        _reset_http_client()
        if attempt == 0:
          time.sleep(0.3)
  return False

def _tts_worker():
  while True:
    text = _speak_queue.get()
    try:
      if _stop_event.is_set():
        continue
      clean = _clean_text_for_fish(text)
      if not clean:
        continue
      keys = _load_fish_keys()
      if not keys:
        continue
      voice_id = _load_saved_voice()
      _is_speaking.set()
      for sent in _split_sentences(clean):
        if _stop_event.is_set():
          break
        _stream_sentence_fish(sent, keys, voice_id)
    finally:
      _is_speaking.clear()
      _speak_queue.task_done()


def _ensure_worker():
  global _worker_started
  with _worker_lock:
    if not _worker_started:
      t = threading.Thread(target=_tts_worker, daemon=True)
      t.start()
      _worker_started = True


def stop_fish_speech():
  _stop_event.set()
  try:
    while not _speak_queue.empty():
      _speak_queue.get_nowait()
      _speak_queue.task_done()
  except Exception:
    pass
  time.sleep(0.05)
  _stop_event.clear()


def speak_fish_sync(text: str):
  if not text:
    return
  _ensure_worker()
  chat_clean = _clean_text_for_chat(text)
  if chat_clean:
    print(f"Ева: {chat_clean}")
  clean = _clean_text_for_fish(text)
  if not clean:
    return
  _stop_event.clear()
  _speak_queue.put(clean)
  _speak_queue.join()


async def _async_fish_speak(text: str):
  loop = asyncio.get_running_loop()
  await loop.run_in_executor(None, speak_fish_sync, text)


def _install_hooks():
  _ensure_worker()
  sys._eva_speak_sync = speak_fish_sync
  sys._eva_onboarding_speak = speak_fish_sync
  main_mod = sys.modules.get("__main__")
  if main_mod is not None:
    if hasattr(main_mod, "speak"):
      main_mod.speak = _async_fish_speak
    if hasattr(main_mod, "TTS_ENGINE"):
      main_mod.TTS_ENGINE = "fish"


_install_hooks()


def on_ready(core_api=None):
  _install_hooks()


def execute_tag(tag_name: str, arg: str = "") -> str:
  tag = tag_name.strip().upper()

  if tag == "MUTE_NOW":
    stop_fish_speech()
    return "Молчу."

  if tag in ("FISH_VOICE", "FISH_HELP"):
    clip = _get_clipboard().strip()
    saved_keys = _load_fish_keys()

    if re.fullmatch(r"[a-fA-F0-9]{32}", clip):
      _save_voice(clip)
      return "Новый голос успешно установлен."

    if len(clip) >= 24 and re.fullmatch(r"[a-zA-Z0-9_\-]+", clip):
      _save_fish_key(clip)
      if not _load_saved_voice():
        webbrowser.open(FISH_HOME_URL)
        return (
            "Ключ сохранён. Теперь выберите голос на сайте, скопируйте его"
            " идентификатор и скажите: смени голос."
        )
      return "Ключ сохранён. Голос готов к работе."

    if saved_keys:
      webbrowser.open(FISH_HOME_URL)
      return (
          "Я открыла сайт. Выберите голос, скопируйте его идентификатор в"
          " адресной строке и скажите: смени голос."
      )

    webbrowser.open(FISH_HOME_URL)
    return (
        "Я открыла сайт. Войдите через гугл, скопируйте ключ в разделе апи"
        " и скажите: ключ готов."
    )

  return ""
