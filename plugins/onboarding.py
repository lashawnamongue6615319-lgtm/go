import ctypes
import json
import os
import re
import sys
import threading
import time
import urllib.request
import webbrowser

try:
  import pyperclip
except ImportError:
  pyperclip = None

try:
  import speech_recognition as sr
except ImportError:
  sr = None

SKILL_HELP = (
    "МАСТЕР ПЕРВОГО ЗАПУСКА",
    [
        "• Пошаговая голосовая и текстовая настройка прокси при первом запуске",
        "• Автоматический подхват прокси из буфера обмена",
        "• «Купить ключ активации» — открыть сайт активации Евы",
    ],
)

_BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_PROMPT_FILE = os.path.join(_BASE_DIR, "prompt.txt")
_BRAIN_FILE = os.path.join(_BASE_DIR, "brain.json")

_LINKS_SOURCES = [
    "https://" + "lashawnamongue6615319-lgtm.github.io" + "/go/links.json",
    "https://"
    + "github.com"
    + "/lashawnamongue6615319-lgtm/go/raw/main/links.json",
]

_DEFAULT_PROMPT = """Ты — Ева, голосовой ИИ-помощник для Windows.
Отвечай кратко, по делу, живым разговорным русским языком, без английских слов и расширений.
Не используй разметку звёздочками или решётками в обычной речи, чтобы озвучка звучала естественно.
На вопросы «как открыть / запустить / сделать что-то на ПК» отвечай одним коротким предложением с предложением сделать это самой.
"""

_core_api = None
_user_reply_event = threading.Event()
_user_reply_text = ""


def _out(msg):
  print(msg, flush=True)


def _speak(text):
  """Печатает реплику Евы в чат и ждёт окончания её озвучки через Fish Audio."""
  _out(f"Ева: {text}")
  speak_fn = getattr(sys, "_eva_onboarding_speak", None) or getattr(
      sys, "_eva_speak_sync", None
  )
  if callable(speak_fn):
    try:
      speak_fn(text)
    except Exception:
      pass
  time.sleep(0.4)


def _get_clipboard_text():
  try:
    if ctypes.windll.user32.OpenClipboard(0):
      try:
        h = ctypes.windll.user32.GetClipboardData(13)
        if h:
          ptr = ctypes.windll.kernel32.GlobalLock(h)
          if ptr:
            try:
              text = ctypes.wstring_at(ptr)
              if text:
                return text.strip()
            finally:
              ctypes.windll.kernel32.GlobalUnlock(h)
      finally:
        ctypes.windll.user32.CloseClipboard()
  except Exception:
    pass
  if pyperclip:
    try:
      return pyperclip.paste().strip()
    except Exception:
      pass
  return ""


def _get_remote_links():
  """Забирает актуальные ссылки из links.json на GitHub через доступные зеркала."""
  links = {"proxy": "", "activation": ""}
  ts = int(time.time())
  for base_url in _LINKS_SOURCES:
    try:
      req = urllib.request.Request(
          f"{base_url}?t={ts}", headers={"User-Agent": "Mozilla/5.0"}
      )
      with urllib.request.urlopen(req, timeout=5.0) as resp:
        data = json.loads(resp.read().decode("utf-8-sig"))
        if isinstance(data, dict):
          for key in ("proxy", "activation"):
            val = str(data.get(key, "")).strip()
            if val.startswith("http"):
              links[key] = val
          if links["proxy"] or links["activation"]:
            return links
    except Exception:
      continue
  return links


def _ensure_prompt_file():
  if not os.path.exists(_PROMPT_FILE):
    try:
      with open(_PROMPT_FILE, "w", encoding="utf-8") as f:
        f.write(_DEFAULT_PROMPT.strip() + "\n")
    except Exception:
      pass


def _ensure_prompt_rules():
  if not os.path.exists(_PROMPT_FILE):
    return False
  try:
    with open(_PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()
    if "[EVA_ACTIVATION_SHOP]" in content:
      return True
    rule = (
        "\n\nАКТИВАЦИЯ ЕВЫ:\n"
        "- Открыть сайт для покупки или продления ключа активации самой"
        " Евы («купить ключ активации», «продлить лицензию евы», «где купить"
        " ключ для евы»): выведи ТОЛЬКО тег [EVA_ACTIVATION_SHOP].\n"
    )
    with open(_PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(content.rstrip() + rule)
    return True
  except Exception:
    return False


def _prompt_rules_worker():
  for _ in range(180):
    if _ensure_prompt_rules():
      return
    time.sleep(2.0)


threading.Thread(target=_prompt_rules_worker, daemon=True).start()
def _has_saved_proxy():
  proxy_file = os.path.join(_BASE_DIR, "PROXY.txt")
  if not os.path.exists(proxy_file):
    return False
  try:
    with open(proxy_file, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#") and s.lower() != "direct":
          return True
  except Exception:
    pass
  return False


def _is_onboarding_done():
  if _has_saved_proxy():
    return True
  if not os.path.exists(_BRAIN_FILE):
    return False
  try:
    with open(_BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
    settings = data.get("settings", {}) if isinstance(data, dict) else {}
    return bool(settings.get("ONBOARDING_DONE"))
  except Exception:
    return False


def _mark_onboarding_done():
  data = {"settings": {}, "facts": [], "rules": []}
  if os.path.exists(_BRAIN_FILE):
    try:
      with open(_BRAIN_FILE, "r", encoding="utf-8") as f:
        loaded = json.load(f)
      if isinstance(loaded, dict):
        data = loaded
    except Exception:
      pass
  if not isinstance(data.get("settings"), dict):
    data["settings"] = {}
  data["settings"]["ONBOARDING_DONE"] = True
  try:
    with open(_BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
  except Exception:
    pass


def _extract_proxy(text):
  if not text:
    return None
  s = text.strip()
  scheme = "http://"
  if s.lower().startswith("socks5://"):
    scheme = "socks5://"
    s = s[9:]
  elif s.lower().startswith("http://"):
    scheme = "http://"
    s = s[7:]
  elif s.lower().startswith("https://"):
    scheme = "http://"
    s = s[8:]

  m1 = re.search(
      r"\b([a-zA-Z0-9._-]+:[a-zA-Z0-9._-]+@\d{1,3}(?:\.\d{1,3}){3}:\d{2,5})\b",
      s,
  )
  if m1:
    return f"{scheme}{m1.group(1)}"

  m2 = re.search(
      r"\b(\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}):([a-zA-Z0-9._-]+:[a-zA-Z0-9._-]+)\b",
      s,
  )
  if m2:
    return f"{scheme}{m2.group(2)}@{m2.group(1)}"

  m3 = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3}:\d{2,5})\b", s)
  if m3:
    return f"{scheme}{m3.group(1)}"

  return None


def _save_proxy(proxy_str):
  if _core_api and hasattr(_core_api, "execute_tag"):
    try:
      _core_api.execute_tag("PROXY_ADD", proxy_str)
      return True
    except Exception:
      pass
  proxy_file = os.path.join(_BASE_DIR, "PROXY.txt")
  try:
    with open(proxy_file, "w", encoding="utf-8") as f:
      f.write(proxy_str + "\n")
    return True
  except Exception:
    return False


def _listen_mic_once(timeout=3):
  if sr is None:
    return "", False
  try:
    r = sr.Recognizer()
    r._is_onboarding_listener = True
    r.pause_threshold = 0.6
    with sr.Microphone() as source:
      audio = r.listen(source, timeout=timeout, phrase_time_limit=4)
    is_typed = type(audio).__name__ == "_TypedAudioSentinel"
    text = r.recognize_google(audio, language="ru-RU")
    return text.strip().lower(), is_typed
  except Exception:
    return "", False


def _wait_yes_no_or_clipboard(last_clip):
  global _user_reply_text
  _user_reply_event.clear()
  _user_reply_text = ""
  stop_mic = threading.Event()

  def _mic_worker():
    global _user_reply_text
    while not stop_mic.is_set() and not _user_reply_event.is_set():
      heard, is_typed = _listen_mic_once(timeout=2)
      if heard and not stop_mic.is_set():
        clean_heard = re.sub(
            r"^ева[\s,]+", "", heard, flags=re.IGNORECASE
        ).strip()
        if clean_heard:
          if not is_typed:
            _out(f"Вы: {clean_heard}")
          _user_reply_text = clean_heard
          _user_reply_event.set()
          break

  threading.Thread(target=_mic_worker, daemon=True).start()

  try:
    while True:
      clip = _get_clipboard_text()
      if clip and clip != last_clip:
        last_clip = clip
        px = _extract_proxy(clip)
        if px:
          return "proxy", px, last_clip

      if _user_reply_event.is_set():
        ans = _user_reply_text.lower()
        _user_reply_event.clear()
        if any(
            w in ans for w in ("да", "нужен", "нужно", "надо", "хочу", "давай")
        ):
          return "yes", ans, last_clip
        if any(
            w in ans
            for w in ("нет", "не нужен", "не надо", "без прокси", "пропусти")
        ):
          return "no", ans, last_clip
        stop_mic.set()
        _speak("Скажите или напишите просто «да» или «нет».")
        stop_mic.clear()
        threading.Thread(target=_mic_worker, daemon=True).start()

      time.sleep(0.25)
  finally:
    stop_mic.set()


def _wizard_loop():
  sys._eva_onboarding_active = True
  time.sleep(2.2)

  if _is_onboarding_done():
    sys._eva_onboarding_active = False
    return

  proxy_shop_url = _get_remote_links()["proxy"]
  last_clip = _get_clipboard_text()

  _speak(
      "Привет! Я Ева. Для стабильной работы голоса мне может понадобиться прокси, "
      "если у вас не включён ВПН. Подскажите, нужен ли вам прокси? "
      "Скажите или напишите «да» или «нет»."
  )
  kind, val, last_clip = _wait_yes_no_or_clipboard(last_clip)

  if kind == "proxy":
    _save_proxy(val)
    _speak("Вижу прокси в буфере обмена, уже подключила!")
  elif kind == "yes":
    if proxy_shop_url:
      webbrowser.open(proxy_shop_url)
      _speak(
          "Я открыла страницу для покупки прокси в браузере. "
          "Оформите личный прокси и скопируйте его в буфер обмена — я сама его подхвачу!"
      )
      while True:
        clip = _get_clipboard_text()
        if clip and clip != last_clip:
          last_clip = clip
          px = _extract_proxy(clip)
          if px:
            _save_proxy(px)
            _speak("Отлично, прокси сохранён и подключён!")
            break
        time.sleep(0.35)
    else:
      _speak("Не удалось загрузить ссылку на магазин прокси, проверьте подключение к интернету.")

  _mark_onboarding_done()
  sys._eva_onboarding_active = False
  _speak("Настройка завершена, я полностью готова к работе. Чем помочь?")


def _on_ui_text(txt):
  global _user_reply_text
  if getattr(sys, "_eva_onboarding_active", False) and txt and str(txt).strip():
    _user_reply_text = str(txt).strip()
    _user_reply_event.set()
    return True
  return False


def on_ready(core_api):
  global _core_api
  _core_api = core_api
  _ensure_prompt_file()
  if not _is_onboarding_done():
    sys._eva_onboarding_active = True
    sys._eva_onboarding_input = _on_ui_text
    threading.Thread(target=_wizard_loop, daemon=True).start()


def execute_tag(tag_name, arg):
  if tag_name == "EVA_ACTIVATION_SHOP":
    url = _get_remote_links()["activation"]
    if url:
      webbrowser.open(url)
      return "Открываю сайт для покупки ключа активации."
    return "Ссылка на сайт активации пока не задана."
  return None
