import asyncio
import ctypes
import json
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
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

FISH_HOME_URL = "https://fish." + "audio/"
FISH_API_URL = "https://api." + "fish.audio/v1/tts"
FISH_MODEL = "s1"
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

    if "FISH_V5_CLEAN" in content:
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
        "\n\nГОЛОС И ОЗВУЧКА (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!-- FISH_V5_CLEAN"
        " -->\n- На любой вопрос или просьбу сменить, настроить или обновить"
        " голос озвучки, либо при сообщении о скопированном ключе или голосе"
        " выведи СТРОГО ТОЛЬКО тег [FISH_VOICE] без единого слова от себя."
    )

    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + "\n")
  except Exception:
    pass


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def _read_brain_val(key: str) -> str:
  if not os.path.exists(BRAIN_FILE):
    return ""
  try:
    with open(BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
    if isinstance(data, dict):
      for sec in ("settings", "facts", "rules"):
        block = data.get(sec)
        if isinstance(block, dict) and key in block:
          return str(block[key]).strip()
        if isinstance(block, list):
          prefix = f"{key}:"
          for item in block:
            s = str(item).strip()
            if s.startswith(prefix):
              return s[len(prefix) :].strip()
  except Exception:
    pass
  return ""


def _write_brain_val(key: str, val: str):
  try:
    data = {}
    if os.path.exists(BRAIN_FILE):
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        loaded = json.load(f)
        if isinstance(loaded, dict):
          data = loaded
    settings = data.setdefault("settings", {})
    if isinstance(settings, dict):
      settings[key] = val.strip()
    with open(BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
  except Exception:
    pass


def _load_saved_voice() -> str:
  val = _read_brain_val("FISH_VOICE_ID")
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
  clean_id = voice_id.strip()
  _write_brain_val("FISH_VOICE_ID", clean_id)
  try:
    with open(FISH_VOICE_FILE, "w", encoding="utf-8") as f:
      f.write(clean_id)
  except Exception:
    pass


def _load_fish_key() -> str:
  val = _read_brain_val("FISH_API_KEY")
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
  clean_key = api_key.strip()
  _write_brain_val("FISH_API_KEY", clean_key)
  try:
    with open(FISH_KEY_FILE, "w", encoding="utf-8") as f:
      f.write(clean_key)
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
_stop_event = threading.Event()
_clients: dict[str, httpx.Client] = {}
_client_lock = threading.Lock()


def _get_proxy() -> str:
  if "EVA_ACTIVE_PROXY" in os.environ:
    px = os.environ["EVA_ACTIVE_PROXY"].strip()
    return "" if not px or px.lower() == "direct" else px
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#"):
            return "" if s.lower() == "direct" else s
    except Exception:
      pass
  return ""


def _get_http_client(proxy_url: str, force_reset: bool = False) -> httpx.Client:
  with _client_lock:
    cl = _clients.get(proxy_url)
    if force_reset or cl is None or cl.is_closed:
      if cl and not cl.is_closed:
        try:
          cl.close()
        except Exception:
          pass
      cl = httpx.Client(
          proxy=proxy_url or None,
          timeout=httpx.Timeout(connect=5.0, read=18.0, write=5.0, pool=5.0),
          follow_redirects=True,
      )
      _clients[proxy_url] = cl
    return cl


def _clean_text_for_fish(text: str) -> str:
  clean = re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", text)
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


def _stream_sentence_to_queue(
    client: httpx.Client,
    headers: dict,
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

  leftover = b""
  try:
    with client.stream(
        "POST", FISH_API_URL, headers=headers, json=payload
    ) as resp:
      if resp.status_code != 200:
        err_body = resp.read().decode("utf-8", errors="ignore")[:180]
        print(
            f"[Озвучка] Ошибка сервиса {resp.status_code}: {err_body}",
            flush=True,
        )
        error_flag.set()
        return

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
  except Exception as e:
    print(f"[Озвучка] Сбой соединения: {e}", flush=True)
    error_flag.set()


def speak_fish_sync(text: str, use_direct: bool = True) -> bool:
  api_key = _load_fish_key()
  if not api_key:
    print("[Озвучка] Нет ключа доступа в key/FISH_API_KEY.txt", flush=True)
    return False

  clean = _clean_text_for_fish(text)
  if not clean:
    return True

  _stop_event.clear()
  sentences = _split_sentences(clean)
  headers = {
      "Authorization": f"Bearer {api_key}",
      "Content-Type": "application/json",
      "model": FISH_MODEL,
  }
  proxy_url = "" if use_direct else _get_proxy()

  audio_q: queue.Queue = queue.Queue(maxsize=64)
  first_chunk_ok = threading.Event()
  error_flag = threading.Event()

  def _producer():
    try:
      client = _get_http_client(proxy_url, force_reset=not use_direct)
      for sent in sentences:
        if _stop_event.is_set() or error_flag.is_set():
          break
        _stream_sentence_to_queue(
            client, headers, sent, audio_q, first_chunk_ok, error_flag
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
    if use_direct and _get_proxy() and not _stop_event.is_set():
      return speak_fish_sync(text, use_direct=False)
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
        time.sleep(0.20)
  except Exception as e:
    print(f"[Озвучка] Ошибка аудиовыхода: {e}", flush=True)
    return False

  return True
