import asyncio
import ctypes
import json
import os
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
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

FISH_HOME_URL = "https://fish." + "audio/ru/"
FISH_API_URL = "https://api." + "fish.audio/v1/tts"
FISH_MODEL = "s1"
SAMPLE_RATE = 24000

SKILL_HELP = (
    "ГОЛОС И ОЗВУЧКА",
    [
        "• Смени голос — установить скопированный идентификатор или ссылку"
        " голоса",
        "• Замолчи — мгновенно остановить текущую озвучку",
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

    if "FISH_V5_INTENT" in content:
      return

    cleaned_lines = []
    skip_block = False
    for line in content.splitlines():
      if line.strip() in (
          "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:",
          "ГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ):",
          "ГОЛОС И ОЗВУЧКА (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ):",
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
        "\n\nГОЛОС И ОЗВУЧКА (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!-- FISH_V5_INTENT"
        " -->\n- Если пользователь просит сменить, настроить или установить"
        " голос озвучки, спрашивает как поменять голос или сообщает что"
        " скопировал ключ или голос из буфера, выведи СТРОГО ТОЛЬКО тег"
        " [FISH_VOICE] без единого слова от себя."
    )

    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + "\n")
  except Exception as e:
    print(f"[FISH_TTS] Ошибка обновления правил промпта: {e}", flush=True)


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def _read_brain_setting(key: str) -> str:
  if not os.path.exists(BRAIN_FILE):
    return ""
  try:
    with open(BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
    if isinstance(data, dict):
      for section in ("settings", "facts", "rules"):
        sec = data.get(section)
        if isinstance(sec, dict) and key in sec:
          return str(sec[key]).strip()
        if isinstance(sec, list):
          prefix = f"{key}:"
          for item in sec:
            s = str(item).strip()
            if s.startswith(prefix):
              return s[len(prefix) :].strip()
  except Exception:
    pass
  return ""


def _load_saved_voice() -> str:
  val = _read_brain_setting("FISH_VOICE_ID")
  if val:
    return val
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
  val = _read_brain_setting("FISH_API_KEY")
  if val:
    return val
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


def _normalize_proxy(raw: str) -> str:
  s = (raw or "").strip()
  if not s or s.upper() in ("OFF", "NONE", "DIRECT", "0"):
    return ""
  if "://" not in s:
    s = "http://" + s
  return s


def _load_proxy() -> str:
  if not os.path.exists(PROXY_FILE):
    return ""
  try:
    with open(PROXY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return _normalize_proxy(s)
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
      r"fish\.audio/(?:[a-z]{2}/)?(?:m|voice|voices|model)/([a-fA-F0-9]{24,64})",
      text,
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
_clients = {}


def _get_client(proxy: str) -> httpx.Client:
  if proxy not in _clients:
    kwargs = {"timeout": httpx.Timeout(25.0, connect=8.0)}
    if proxy:
      kwargs["proxy"] = proxy
    _clients[proxy] = httpx.Client(**kwargs)
  return _clients[proxy]


def _reset_client(proxy: str):
  old = _clients.pop(proxy, None)
  if old is not None:
    try:
      old.close()
    except Exception:
      pass


def _stream_sentence_pcm(sentence: str, out_stream: sd.RawOutputStream):
  api_key = _load_fish_key()
  if not api_key:
    print("[FISH_TTS] Не найден ключ в key/FISH_API_KEY.txt", flush=True)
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
  proxy = _load_proxy()
  candidates = [proxy, ""] if proxy else [""]

  for candidate_proxy in candidates:
    if _stop_event.is_set():
      return
    try:
      client = _get_client(candidate_proxy)
      with client.stream(
          "POST", FISH_API_URL, json=payload, headers=headers
      ) as resp:
        if resp.status_code != 200:
          err_body = resp.read().decode("utf-8", errors="ignore")[:200]
          print(
              f"[FISH_TTS] Ошибка сервиса озвучки {resp.status_code}:"
              f" {err_body}",
              flush=True,
          )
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
    except Exception as e:
      _reset_client(candidate_proxy)
      print(
          f"[FISH_TTS] Сбой соединения ({'прокси' if candidate_proxy else 'напрямую'}):"
          f" {e}",
          flush=True,
      )


def speak_fish_sync(text: str):
  clean = _clean_text_for_tts(text)
  if not clean:
    return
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
    except Exception as e:
      print(f"[FISH_TTS] Ошибка аудиоустройства: {e}", flush=True)


def stop_speaking():
  _stop_event.set()


def _global_fish_speak(text: str):
  clean = _clean_text_for_tts(text)
  if not clean:
    return
  print(f"Ева: {clean}", flush=True)
  speak_fish_sync(clean)


sys._eva_speak_sync = _global_fish_speak
sys._eva_onboarding_speak = _global_fish_speak


async def _async_speak_hook(text: str):
  loop = asyncio.get_running_loop()
  await loop.run_in_executor(None, _global_fish_speak, text)


def _install_main_hook():
  main_mod = sys.modules.get("__main__")
  if main_mod is not None:
    setattr(main_mod, "speak", _async_speak_hook)


_install_main_hook()


def on_ready(core_api=None):
  _install_main_hook()


def execute_tag(tag_name: str, arg: str = "") -> bool:
  tag = (tag_name or "").strip().upper()
  if tag == "MUTE_NOW":
    stop_speaking()
    return True
  if tag == "FISH_VOICE":
    clip = _read_clipboard()
    voice_id = _extract_voice_id(arg) or _extract_voice_id(clip)
    if voice_id:
      _save_voice(voice_id)
      _global_fish_speak("Готово, я установила новый голос.")
      return True
    if clip and re.fullmatch(r"\s*[a-zA-Z0-9_-]{32,}\s*", clip):
      _save_fish_key(clip)
      _global_fish_speak(
          "Ключ озвучки сохранён. Теперь выбери голос и скопируй его."
      )
      return True
    try:
      webbrowser.open(FISH_HOME_URL)
    except Exception:
      pass
    _global_fish_speak(
        "Зарегистрируйся, выбери голос, скопируй и скажи: смени голос."
    )
    return True
  return False
