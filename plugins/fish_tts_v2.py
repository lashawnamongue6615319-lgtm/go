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
FISH_MODEL = "s1"
SAMPLE_RATE = 24000

SKILL_HELP = ()

_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F1E0-\U0001F1FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "\uFE0F"
    "\u200D"
    "]+",
    flags=re.UNICODE,
)


def _strip_emojis(text: str) -> str:
  cleaned = _EMOJI_RE.sub("", text)
  return re.sub(r"\s{2,}", " ", cleaned).strip()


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

    if "FISH_V5_NO_EMOJI" in content:
      return

    cleaned_lines = []
    skip_block = False
    for line in content.splitlines():
      if line.strip() in (
          "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:",
          "ГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ):",
          "ПРАВИЛО ОФОРМЛЕНИЯ ТЕКСТА (СТРОГО):",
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
              "FISH_V4_ONLY",
          )
      ):
        continue
      cleaned_lines.append(line)

    base_text = "\n".join(cleaned_lines).rstrip()
    base_text += (
        "\n\nГОЛОС И FISH AUDIO (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!--"
        " FISH_V5_NO_EMOJI -->\n- На ЛЮБОЙ вопрос или просьбу о"
        " смене/настройке голоса («как изменить голос», «как сменить голос»,"
        " «как поменять голос», «смени голос», «поменяй голос», «установи новый"
        " голос», «добавь новый голос», а также если пользователь говорит"
        " «скопировал» или «ключ готов» при настройке голоса) выведи СТРОГО"
        " ТОЛЬКО тег [FISH_VOICE] без единого слова от себя.\n\nПРАВИЛО"
        " ОФОРМЛЕНИЯ ТЕКСТА (СТРОГО):\n- В обычном общении на ПК категорически"
        " ЗАПРЕЩЕНО использовать любые эмодзи и смайлики — пиши только чистым"
        " текстом.\n- Исключение: смайлики и эмодзи РАЗРЕШЕНЫ только тогда,"
        " когда ты отвечаешь на входящее сообщение с префиксом [СООБЩЕНИЕ ИЗ"
        " TELEGRAM С ТЕЛЕФОНА ПОЛЬЗОВАТЕЛЯ]:."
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


def _load_fish_keys() -> list[str]:
  keys: list[str] = []
  if not os.path.exists(FISH_KEY_FILE):
    return keys
  try:
    with open(FISH_KEY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#") and s not in keys:
          keys.append(s)
  except Exception:
    pass
  return keys


def _prepend_fish_key(api_key: str):
  clean = api_key.strip()
  if not clean:
    return
  existing = [k for k in _load_fish_keys() if k != clean]
  updated = [clean] + existing
  try:
    with open(FISH_KEY_FILE, "w", encoding="utf-8") as f:
      f.write("\n".join(updated) + "\n")
  except Exception:
    pass
def _read_clipboard_text() -> str:
  user32 = ctypes.windll.user32
  kernel32 = ctypes.windll.kernel32
  kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
  kernel32.GlobalLock.restype = ctypes.c_void_p
  kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
  user32.GetClipboardData.restype = ctypes.c_void_p

  text = ""
  if user32.OpenClipboard(None):
    try:
      handle = user32.GetClipboardData(13)
      if handle:
        ptr = kernel32.GlobalLock(handle)
        if ptr:
          text = ctypes.wstring_at(ptr)
          kernel32.GlobalUnlock(handle)
    finally:
      user32.CloseClipboard()
  return text.strip()


def _extract_voice_id(text: str) -> str:
  match = re.search(r"\b([a-fA-F0-9]{32})\b", text.strip())
  return match.group(1).lower() if match else ""


def _extract_fish_key(text: str) -> str:
  clean = text.strip().strip("\"'`")
  if not clean or " " in clean or "\n" in clean or clean.startswith("http"):
    return ""
  if clean.startswith("sk-or-") or "://" in clean:
    return ""
  if re.fullmatch(r"[A-Za-z0-9_-]{24,128}", clean):
    return clean
  return ""


FISH_VOICE_ID = _load_saved_voice()
_hook_installed = False
_waiting_for_key = False
_exhausted_keys: set[str] = set()
_last_err_msg = ""
_stop_event = threading.Event()
_client_cache = {"proxy": "__INIT__", "client": None}
_client_lock = threading.Lock()


def _log_once(msg: str):
  global _last_err_msg
  if _last_err_msg != msg:
    _last_err_msg = msg
    print(msg, flush=True)


def _get_active_fish_keys() -> list[str]:
  all_keys = _load_fish_keys()
  return [k for k in all_keys if k not in _exhausted_keys]


def _get_proxy_candidates() -> list[str | None]:
  candidates: list[str | None] = []
  if "EVA_ACTIVE_PROXY" in os.environ:
    px = os.environ["EVA_ACTIVE_PROXY"].strip()
    val = None if not px or px.lower() == "direct" else px
    candidates.append(val)
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#"):
            val = None if s.lower() == "direct" else s
            if val not in candidates:
              candidates.append(val)
    except Exception:
      pass
  if None not in candidates:
    candidates.append(None)
  return candidates


def _get_http_client(
    proxy_url: str | None, force_reset: bool = False
) -> httpx.Client:
  with _client_lock:
    if (
        force_reset
        or _client_cache["client"] is None
        or _client_cache["proxy"] != proxy_url
        or _client_cache["client"].is_closed
    ):
      if _client_cache["client"] and not _client_cache["client"].is_closed:
        try:
          _client_cache["client"].close()
        except Exception:
          pass
      _client_cache["proxy"] = proxy_url
      _client_cache["client"] = httpx.Client(
          proxy=proxy_url,
          timeout=httpx.Timeout(connect=4.0, read=15.0, write=5.0, pool=4.0),
          follow_redirects=True,
      )
    return _client_cache["client"]


def _clean_text_for_fish(text: str) -> str:
  clean = re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", text)
  clean = _strip_emojis(clean)
  clean = clean.replace("*", "").replace("#", "").replace("`", "").strip()
  return clean


def _split_sentences(text: str) -> list[str]:
  parts = re.split(r"(?<=[.!?…])\s+", text.strip())
  result = []
  buf = ""
  for p in parts:
    p = p.strip()
    if not p:
      continue
    if len(buf) + len(p) < 18:
      buf = (buf + " " + p).strip()
    else:
      if buf:
        result.append(buf)
      buf = p
  if buf:
    result.append(buf)
  return result if result else [text.strip()]
def _wait_and_save_fish_key():
  global _waiting_for_key, _last_err_msg
  if _waiting_for_key:
    return
  _waiting_for_key = True
  try:
    deadline = time.time() + 600
    while time.time() < deadline:
      if _get_active_fish_keys():
        return
      try:
        clip = _read_clipboard_text()
        found_key = _extract_fish_key(clip)
        if found_key and found_key not in _exhausted_keys:
          _prepend_fish_key(found_key)
          _last_err_msg = ""
          msg = "Новый ключ озвучки сохранён! Голос снова работает."
          print(f"🔑 {msg}", flush=True)
          speak_fish_sync(msg)
          return
      except Exception:
        pass
      time.sleep(0.6)
  finally:
    _waiting_for_key = False


def _stream_sentence_to_queue(
    sentence: str,
    audio_q: queue.Queue,
    first_chunk_ok: threading.Event,
    error_flag: threading.Event,
):
  payload = {
      "text": sentence,
      "format": "pcm",
      "sample_rate": SAMPLE_RATE,
      "chunk_length": 120,
      "latency": "balanced",
  }
  if FISH_VOICE_ID:
    payload["reference_id"] = FISH_VOICE_ID

  active_keys = _get_active_fish_keys()
  if not active_keys:
    _log_once(
        "🔑 Все ключи Фиш Аудио в списке исчерпаны (ошибка 402). Скопируйте"
        " новый ключ API — я добавлю его автоматически."
    )
    threading.Thread(target=_wait_and_save_fish_key, daemon=True).start()
    error_flag.set()
    return

  for key_idx, api_key in enumerate(active_keys):
    if _stop_event.is_set():
      return
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "model": FISH_MODEL,
    }
    key_failed_402 = False

    for proxy_url in _get_proxy_candidates():
      if _stop_event.is_set():
        return
      leftover = b""
      try:
        client = _get_http_client(proxy_url)
        with client.stream(
            "POST", FISH_API_URL, headers=headers, json=payload
        ) as resp:
          if resp.status_code != 200:
            if resp.status_code in (401, 402, 403):
              _exhausted_keys.add(api_key)
              key_failed_402 = True
              rem_count = len(_get_active_fish_keys())
              if rem_count > 0:
                print(
                    f"🔑 Ключ Фиш Аудио #{key_idx + 1} исчерпан ({resp.status_code}),"
                    f" переключаюсь на следующий (осталось: {rem_count})...",
                    flush=True,
                )
              break
            err_body = resp.read().decode("utf-8", errors="ignore")[:120]
            _log_once(
                f"Ошибка голоса Фиш Аудио ({resp.status_code}): {err_body}"
            )
            continue

          for raw in resp.iter_bytes(chunk_size=2048):
            if _stop_event.is_set():
              return
            if not raw:
              continue
            data = leftover + raw
            rem = len(data) % 2
            if rem:
              leftover = data[-rem:]
              data = data[:-rem]
            else:
              leftover = b""
            if data:
              first_chunk_ok.set()
              audio_q.put(data)
          return
      except Exception:
        _get_http_client(proxy_url, force_reset=True)
        continue

    if key_failed_402:
      continue

  if not _get_active_fish_keys():
    _log_once(
        "🔑 Все ключи Фиш Аудио в списке исчерпаны (ошибка 402). Скопируйте"
        " новый ключ API — я добавлю его автоматически."
    )
    threading.Thread(target=_wait_and_save_fish_key, daemon=True).start()
  else:
    _log_once("Ошибка голоса Фиш Аудио: нет соединения с сервером озвучки.")
  error_flag.set()


def speak_fish_sync(text: str, retry: bool = True) -> bool:
  if not _load_fish_keys():
    _log_once("🔑 Нет ключей озвучки в key/FISH_API_KEY.txt — жду ключ в буфере.")
    threading.Thread(target=_wait_and_save_fish_key, daemon=True).start()
    return False

  if not _get_active_fish_keys():
    threading.Thread(target=_wait_and_save_fish_key, daemon=True).start()
    return False

  clean = _clean_text_for_fish(text)
  if not clean:
    return True

  _stop_event.clear()
  sentences = _split_sentences(clean)

  audio_q: queue.Queue = queue.Queue(maxsize=64)
  first_chunk_ok = threading.Event()
  error_flag = threading.Event()

  def _producer():
    try:
      for sent in sentences:
        if _stop_event.is_set() or error_flag.is_set():
          break
        _stream_sentence_to_queue(sent, audio_q, first_chunk_ok, error_flag)
    finally:
      audio_q.put(None)

  prod_thread = threading.Thread(target=_producer, daemon=True)
  prod_thread.start()

  while not first_chunk_ok.is_set() and not error_flag.is_set():
    if _stop_event.is_set():
      return True
    if not prod_thread.is_alive():
      break
    first_chunk_ok.wait(timeout=0.05)

  if error_flag.is_set() or not first_chunk_ok.is_set():
    return False

  try:
    with sd.RawOutputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=1024
    ) as stream:
      while True:
        if _stop_event.is_set():
          break
        chunk = audio_q.get()
        if chunk is None:
          break
        stream.write(chunk)
      if not _stop_event.is_set():
        time.sleep(0.2)
  except Exception as e:
    _log_once(f"Ошибка звуковой карты: {e}")
    return False

  return True


def _global_fish_speak(clean_text: str):
  if getattr(sys, "_eva_onboarding_active", False):
    return
  if clean_text:
    print(f"Ева: {clean_text}", flush=True)
    speak_fish_sync(clean_text)


async def _global_fish_speak_async(clean_text: str):
  if getattr(sys, "_eva_onboarding_active", False):
    return
  if clean_text:
    print(f"Ева: {clean_text}", flush=True)
    await asyncio.to_thread(speak_fish_sync, clean_text)


sys._eva_speak_sync = _global_fish_speak
sys._eva_onboarding_speak = speak_fish_sync


def _delayed_install_hook():
  global _hook_installed
  for _ in range(40):
    main_mod = sys.modules.get("__main__")
    if main_mod:
      if hasattr(main_mod, "speak_sync") and not _hook_installed:
        main_mod.speak_sync = _global_fish_speak
        _hook_installed = True
      if hasattr(main_mod, "speak"):
        main_mod.speak = _global_fish_speak_async
      if _hook_installed:
        return
    time.sleep(0.05)


def execute_tag(tag_name: str, arg: str = ""):
  global FISH_VOICE_ID, _last_err_msg
  if tag_name == "MUTE_NOW":
    _stop_event.set()
    try:
      sd.stop()
    except Exception:
      pass
    print("🤫 Ева замолчала.", flush=True)
    return True

  elif tag_name in ("FISH_VOICE", "FISH_HELP"):
    clip = _read_clipboard_text()
    if not _get_active_fish_keys():
      clip_key = _extract_fish_key(clip)
      if clip_key and clip_key not in _exhausted_keys:
        _prepend_fish_key(clip_key)
        _last_err_msg = ""
        msg = "Новый ключ озвучки сохранён! Голос снова работает."
        print(f"🔑 {msg}", flush=True)
        speak_fish_sync(msg)
        return True

      ask_key_msg = (
          "Я открыла сайт Фиш Аудио. Создайте и скопируйте новый ключ"
          " доступа — я сразу его добавлю."
      )
      print(f"🔑 {ask_key_msg}", flush=True)
      webbrowser.open(FISH_HOME_URL)
      threading.Thread(target=_wait_and_save_fish_key, daemon=True).start()
      return True

    new_id = _extract_voice_id(arg) if arg else ""
    if not new_id:
      new_id = _extract_voice_id(clip)

    if new_id:
      FISH_VOICE_ID = new_id
      _save_voice(new_id)
      print(f"🎙️ Готово! Установлен новый голос: {new_id}", flush=True)
      speak_fish_sync("Готово, новый голос применён!")
      return True
    else:
      ask_id_msg = (
          "Скопируйте идентификатор нужного голоса и скажите: Смени голос."
      )
      print(f"🎙️ {ask_id_msg}", flush=True)
      speak_fish_sync(ask_id_msg)
      return True

  return False


threading.Thread(target=_delayed_install_hook, daemon=True).start()
