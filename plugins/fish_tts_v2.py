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
FISH_FREE_MODEL = "s2.1-pro-free"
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


def _extract_token_from_text(raw: str) -> str:
  if not raw:
    return ""
  clean = raw.strip().strip("\"'`<>[]()")
  if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", clean):
    return clean
  matches = re.findall(r"\b[A-Za-z0-9_-]{32,128}\b", raw)
  for m in matches:
    if not m.lower().startswith("http"):
      return m
  return ""


def _get_proxy() -> str | None:
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        p = f.read().strip()
        if p and not p.startswith("#"):
          return p
    except Exception:
      pass
  return None


FISH_API_KEY = _load_fish_key()
FISH_VOICE_ID = _load_saved_voice()

_stop_event = threading.Event()
_speak_lock = threading.Lock()
_wizard_state = "IDLE"
_client_lock = threading.Lock()
_client_cache = {"proxy": "__UNSET__", "client": None}
_active_model = FISH_MODEL


def _get_http_client(
    force_reset: bool = False, ignore_proxy: bool = False
) -> httpx.Client:
  proxy_url = None if ignore_proxy else _get_proxy()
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
          timeout=httpx.Timeout(connect=5.0, read=18.0, write=5.0, pool=5.0),
          follow_redirects=True,
      )
    return _client_cache["client"]


def _clean_text_for_fish(text: str) -> str:
  if not text:
    return ""
  cleaned = re.sub(r"\[[A-Z0-9_]+(?::[^\]]*)?\]", "", text)
  cleaned = cleaned.replace("*", "").replace("#", "").replace("`", "")
  cleaned = _strip_emojis(cleaned)
  cleaned = re.sub(r"\s+", " ", cleaned).strip()
  return cleaned


def _split_sentences(text: str) -> list[str]:
  parts = re.split(r"(?<=[.!?…])\s+|\n+", text)
  sentences = [p.strip() for p in parts if p and p.strip()]
  if not sentences:
    return []
  merged = []
  for s in sentences:
    if merged and len(merged[-1]) < 18:
      merged[-1] = f"{merged[-1]} {s}"
    else:
      merged.append(s)
  return merged
def _stream_sentence_to_queue(
    client: httpx.Client,
    headers: dict,
    sentence: str,
    audio_q: queue.Queue,
    first_chunk_ok: threading.Event,
    error_flag: threading.Event,
    status_holder: dict,
):
  global _active_model
  payload = {
      "text": sentence,
      "format": "pcm",
      "sample_rate": SAMPLE_RATE,
      "latency": "balanced",
  }
  if FISH_VOICE_ID:
    payload["reference_id"] = FISH_VOICE_ID

  req_headers = dict(headers)
  req_headers["model"] = _active_model

  try:
    with client.stream(
        "POST", FISH_API_URL, json=payload, headers=req_headers
    ) as resp:
      if resp.status_code == 402 and _active_model != FISH_FREE_MODEL:
        _active_model = FISH_FREE_MODEL
        status_holder["switched_free"] = True
        error_flag.set()
        return
      if resp.status_code != 200:
        err_body = resp.read()[:160]
        print(f"[Fish Audio] Ошибка {resp.status_code}: {err_body}")
        error_flag.set()
        return

      leftover = b""
      for chunk in resp.iter_bytes(chunk_size=2048):
        if _stop_event.is_set():
          break
        if not chunk:
          continue
        data = leftover + chunk
        even_len = len(data) - (len(data) % 2)
        if even_len > 0:
          audio_q.put(data[:even_len])
          first_chunk_ok.set()
        leftover = data[even_len:]
  except Exception as e:
    if not _stop_event.is_set():
      print(f"[Fish Audio] Сбой стриминга: {e}")
      error_flag.set()


def speak_fish_sync(text: str, retry: bool = True) -> bool:
  global FISH_API_KEY, FISH_VOICE_ID, _active_model
  if not FISH_API_KEY:
    FISH_API_KEY = _load_fish_key()
  if not FISH_VOICE_ID:
    FISH_VOICE_ID = _load_saved_voice()

  clean = _clean_text_for_fish(text)
  if not clean or not FISH_API_KEY:
    return False

  sentences = _split_sentences(clean)
  if not sentences:
    return False

  _stop_event.clear()
  headers = {
      "Authorization": f"Bearer {FISH_API_KEY}",
      "Content-Type": "application/json",
      "model": _active_model,
  }

  audio_q: queue.Queue = queue.Queue()
  first_chunk_ok = threading.Event()
  error_flag = threading.Event()
  status_holder = {"switched_free": False}

  def _producer():
    try:
      client = _get_http_client(force_reset=not retry, ignore_proxy=not retry)
      for sent in sentences:
        if _stop_event.is_set() or error_flag.is_set():
          break
        _stream_sentence_to_queue(
            client,
            headers,
            sent,
            audio_q,
            first_chunk_ok,
            error_flag,
            status_holder,
        )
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
    if status_holder["switched_free"] and not _stop_event.is_set():
      return speak_fish_sync(text, retry=retry)
    if retry and not _stop_event.is_set():
      return speak_fish_sync(text, retry=False)
    return False

  try:
    with sd.RawOutputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=1024
    ) as stream:
      while True:
        if _stop_event.is_set():
          break
        item = audio_q.get()
        if item is None:
          break
        stream.write(item)
    return True
  except Exception as e:
    print(f"[Fish Audio] Ошибка вывода звука: {e}")
    return False


def _print_eva_chat(clean: str):
  if not clean:
    return
  try:
    main_mod = sys.modules.get("__main__")
    ts = time.strftime("%H:%M")
    line = f"[{ts}] Ева: {clean}\n"
    if (
        main_mod
        and hasattr(main_mod, "log_box")
        and hasattr(main_mod, "root")
    ):
      def _insert():
        try:
          main_mod.log_box.insert("end", line)
          main_mod.log_box.see("end")
        except Exception:
          pass
      main_mod.root.after(0, _insert)
    else:
      print(line, end="")
  except Exception:
    pass


def _global_fish_speak(text: str):
  if getattr(sys, "_eva_onboarding_active", False):
    return
  clean = _clean_text_for_fish(text)
  if not clean:
    return
  _print_eva_chat(clean)
  with _speak_lock:
    speak_fish_sync(clean)


def _onboarding_fish_speak(text: str):
  clean = _clean_text_for_fish(text)
  if not clean:
    return
  with _speak_lock:
    speak_fish_sync(clean)


async def _async_fish_speak(text: str):
  await asyncio.to_thread(_global_fish_speak, text)


def _install_global_tts_hook():
  sys._eva_speak_sync = _global_fish_speak
  sys._eva_onboarding_speak = _onboarding_fish_speak
  main_mod = sys.modules.get("__main__")
  if main_mod is not None:
    if hasattr(main_mod, "speak"):
      main_mod.speak = _async_fish_speak
    if hasattr(main_mod, "speak_sync"):
      main_mod.speak_sync = _global_fish_speak
    if hasattr(main_mod, "say"):
      main_mod.say = _global_fish_speak


_install_global_tts_hook()
def _wizard_guide_and_watch():
  global FISH_API_KEY, FISH_VOICE_ID, _wizard_state, _active_model
  _wizard_state = "WAIT_KEY"
  try:
    webbrowser.open(FISH_HOME_URL)
  except Exception:
    pass

  _global_fish_speak(
      "Открыла сайт Фиш Аудио. Нажмите Sign In, войдите через почту Гугл и"
      " скопируйте ваш ключ АПИ. Я жду и подхвачу его автоматически."
  )

  initial_clip = _read_clipboard_text()
  detected_key = ""
  deadline_key = time.time() + 180

  while time.time() < deadline_key and _wizard_state == "WAIT_KEY":
    time.sleep(1.0)
    clip = _read_clipboard_text()
    if not clip or clip == initial_clip:
      continue
    token = _extract_token_from_text(clip)
    if token and token != FISH_API_KEY:
      detected_key = token
      break

  if not detected_key:
    _wizard_state = "IDLE"
    _global_fish_speak(
        "Время ожидания ключа вышло. Когда скопируете ключ, скажите: Ева, смени голос."
    )
    return

  FISH_API_KEY = detected_key
  _active_model = FISH_MODEL
  _save_fish_key(detected_key)
  _wizard_state = "WAIT_VOICE"

  _global_fish_speak(
      "Отлично, новый ключ АПИ сохранила! Теперь на сайте откройте каталог"
      " голосов, выберите понравившийся голос и скопируйте его идентификатор. Я"
      " снова подхвачу его из буфера."
  )

  last_clip = _read_clipboard_text()
  detected_voice = ""
  deadline_voice = time.time() + 180

  while time.time() < deadline_voice and _wizard_state == "WAIT_VOICE":
    time.sleep(1.0)
    clip = _read_clipboard_text()
    if not clip or clip == last_clip:
      continue
    token = _extract_token_from_text(clip)
    if token and token != FISH_API_KEY:
      detected_voice = token
      break

  _wizard_state = "IDLE"
  if not detected_voice:
    _global_fish_speak(
        "Идентификатор голоса не скопирован, оставила текущий голос."
    )
    return

  FISH_VOICE_ID = detected_voice
  _save_voice(detected_voice)
  _global_fish_speak("Новый голос успешно установлен! Теперь я звучу так.")


def execute_tag(tag_name: str, arg: str = "") -> str:
  global FISH_API_KEY, FISH_VOICE_ID, _wizard_state, _active_model
  tag = (tag_name or "").strip().upper()
  arg = (arg or "").strip()

  if tag == "MUTE_NOW":
    _stop_event.set()
    return ""

  if tag == "FISH_VOICE":
    if arg:
      token = _extract_token_from_text(arg)
      if token:
        if _wizard_state == "WAIT_KEY":
          FISH_API_KEY = token
          _active_model = FISH_MODEL
          _save_fish_key(token)
          _wizard_state = "WAIT_VOICE"
          return (
              "Ключ АПИ сохранила. Теперь скопируйте идентификатор выбранного"
              " голоса на сайте."
          )
        else:
          FISH_VOICE_ID = token
          _save_voice(token)
          _wizard_state = "IDLE"
          return "Новый голос успешно установлен."

    if _wizard_state != "IDLE":
      return (
          "Мастер смены голоса уже запущен. Просто скопируйте ключ или"
          " идентификатор голоса."
      )

    threading.Thread(target=_wizard_guide_and_watch, daemon=True).start()
    return ""

  return None


def on_ready(core_api=None):
  _install_global_tts_hook()
