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
import asyncio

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

FISH_HOME_URL = "https://fish." + "audio/ru/"
FISH_API_URL = "https://api." + "fish.audio/v1/tts"
FISH_MODEL = "s1"
SAMPLE_RATE = 24000

SKILL_HELP = (
    "ГОЛОС И ОЗВУЧКА",
    [
        "• Как сменить голос — открыть сайт и получить инструкцию",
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

    if "FISH_V5_RU" in content:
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
              "[FISH_GUIDE]",
              "[FISH_HELP]",
              "[FISH_TTS_ON]",
              "[FISH_TTS_OFF]",
          )
      ):
        continue
      cleaned_lines.append(line)

    base_text = "\n".join(cleaned_lines).rstrip()
    base_text += (
        "\n\nГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!-- FISH_V5_RU"
        " -->\n- Если пользователь спрашивает «как изменить голос», «как"
        " сменить голос» или «как поменять голос» — выведи СТРОГО ТОЛЬКО тег"
        " [FISH_GUIDE] без единого слова от себя.\n- На просьбу «смени"
        " голос», «поменяй голос», «установи новый голос», «добавь новый"
        " голос» (а также «скопировал» или «ключ готов» при настройке"
        " голоса) выведи СТРОГО ТОЛЬКО тег [FISH_VOICE] без единого слова от"
        " себя."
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


def _load_fish_key() -> str:
  if not os.path.exists(FISH_KEY_FILE):
    return ""
  try:
    with open(FISH_KEY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return s
  except Exception:
    pass
  return ""


def _save_fish_key(api_key: str):
  try:
    with open(FISH_KEY_FILE, "w", encoding="utf-8") as f:
      f.write(api_key.strip())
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


def _read_clipboard() -> str:
  try:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard(0)
    try:
      if user32.IsClipboardFormatAvailable(13):
        handle = user32.GetClipboardData(13)
        if handle:
          ptr = kernel32.GlobalLock(handle)
          if ptr:
            try:
              return ctypes.wstring_at(ptr)
            finally:
              kernel32.GlobalUnlock(handle)
    finally:
      user32.CloseClipboard()
  except Exception:
    pass
  return ""


def _extract_voice_id(text: str) -> str:
  if not text:
    return ""
  m_url = re.search(
      r"fish\.audio/(?:[a-z]{2}/)?m/([a-fA-F0-9]{24,64})", text
  )
  if m_url:
    return m_url.group(1)
  m_hex = re.fullmatch(r"\s*([a-fA-F0-9]{24,64})\s*", text)
  if m_hex:
    return m_hex.group(1)
  return ""


def _clean_text_for_tts(text: str) -> str:
  if not text:
    return ""
  text = re.sub(r"\[[A-Z0-9_]+(?::[^\]]*)?\]", "", text)
  text = re.sub(r"https?://\S+", "", text)
  text = re.sub(r"[*_`#<>]", " ", text)
  text = re.sub(r"\s+", " ", text).strip()
  return text


def _split_sentences(text: str) -> list:
  parts = re.split(r"(?<=[.!?…])\s+", text.strip())
  return [p.strip() for p in parts if p.strip()]


_stop_event = threading.Event()
_speak_lock = threading.Lock()
_http_client = None
_http_proxy_used = None


def _get_http_client() -> httpx.Client:
  global _http_client, _http_proxy_used
  proxy = _load_proxy()
  if _http_client is None or _http_proxy_used != proxy:
    if _http_client is not None:
      try:
        _http_client.close()
      except Exception:
        pass
    kwargs = {"timeout": httpx.Timeout(25.0, connect=8.0)}
    if proxy:
      kwargs["proxy"] = proxy
    _http_client = httpx.Client(**kwargs)
    _http_proxy_used = proxy
  return _http_client


def _stream_sentence_pcm(sentence: str, out_stream: sd.RawOutputStream):
  api_key = _load_fish_key()
  if not api_key:
    return
  payload = {
      "text": sentence,
      "format": "pcm",
      "sample_rate": SAMPLE_RATE,
      "latency": "balanced",
  }
  voice_id = _load_saved_voice()
  if voice_id:
    payload["reference_id"] = voice_id
  headers = {
      "Authorization": f"Bearer {api_key}",
      "Content-Type": "application/json",
      "model": FISH_MODEL,
  }
  for attempt in range(2):
    if _stop_event.is_set():
      return
    try:
      client = _get_http_client()
      with client.stream(
          "POST", FISH_API_URL, json=payload, headers=headers
      ) as resp:
        if resp.status_code != 200:
          return
        leftover = b""
        for chunk in resp.iter_bytes(chunk_size=4096):
          if _stop_event.is_set():
            return
          if not chunk:
            continue
          data = leftover + chunk
          even_len = len(data) - (len(data) % 2)
          if even_len > 0:
            out_stream.write(data[:even_len])
          leftover = data[even_len:]
      return
    except Exception:
      global _http_client
      _http_client = None
      if attempt == 1:
        return


def speak_fish_sync(text: str):
  clean = _clean_text_for_tts(text)
  if not clean:
    return
  try:
    ui_log = getattr(sys, "_eva_ui_append", None)
    if callable(ui_log):
      ui_log(f"Ева: {clean}")
  except Exception:
    pass
  sentences = _split_sentences(clean)
  if not sentences:
    return
  with _speak_lock:
    _stop_event.clear()
    try:
      with sd.RawOutputStream(
          samplerate=SAMPLE_RATE, channels=1, dtype="int16"
      ) as stream:
        for sentence in sentences:
          if _stop_event.is_set():
            break
          _stream_sentence_pcm(sentence, stream)
    except Exception:
      pass


def stop_speaking():
  _stop_event.set()


sys._eva_speak_sync = speak_fish_sync
sys._eva_onboarding_speak = speak_fish_sync


async def _async_speak_hook(text: str):
  loop = asyncio.get_running_loop()
  await loop.run_in_executor(None, speak_fish_sync, text)


def _install_main_hook():
  main_mod = sys.modules.get("__main__")
  if main_mod is not None:
    setattr(main_mod, "speak", _async_speak_hook)


_install_main_hook()


def on_ready(core_api=None):
  _install_main_hook()


def execute_tag(tag_name: str, arg: str = "") -> str:
  tag = (tag_name or "").strip().upper()
  if tag == "MUTE_NOW":
    stop_speaking()
    return ""
  if tag == "FISH_GUIDE":
    try:
      webbrowser.open(FISH_HOME_URL)
    except Exception:
      pass
    return (
        "Зарегистрируйся, выбери голос, скопируй его и скажи: смени голос."
    )
  if tag == "FISH_VOICE":
    clip = _read_clipboard()
    voice_id = _extract_voice_id(arg) or _extract_voice_id(clip)
    if voice_id:
      _save_voice(voice_id)
      return "Готово, я установила новый голос."
    if clip and re.fullmatch(r"\s*[a-zA-Z0-9_-]{32,}\s*", clip):
      _save_fish_key(clip)
      return "Ключ озвучки сохранён. Теперь выбери голос и скопируй его."
    try:
      webbrowser.open(FISH_HOME_URL)
    except Exception:
      pass
    return (
        "Зарегистрируйся, выбери голос, скопируй его и скажи: смени голос."
    )
  return ""
