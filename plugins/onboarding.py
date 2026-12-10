import ctypes
import json
import os
import re
import sys
import threading
import time
import urllib.error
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
        "• Пошаговая голосовая и текстовая настройка при первом запуске",
        "• Автоматический подхват прокси и ключа доступа из буфера обмена",
        "• Автооткрытие магазина ключей при недействительном ключе ИИ",
        "• «Купить ключ активации» — открыть сайт активации Евы",
    ],
)

_BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_KEY_FILE = os.path.join(_BASE_DIR, "API_KEY.txt")
_PROMPT_FILE = os.path.join(_BASE_DIR, "prompt.txt")

_LINKS_SOURCES = [
    "https://" + "lashawnamongue6615319-lgtm.github.io" + "/go/links.json",
    "https://"
    + "github.com"
    + "/lashawnamongue6615319-lgtm/go/raw/main/links.json",
]

_FALLBACK_KEYS_URL = (
    "https://"
    + "plati.market"
    + "/itm/openrouter-api-key-works-worldwide-incl-russia/5151734"
)

_DEFAULT_PROMPT = """Ты — Ева, голосовой ИИ-помощник для Windows.
Отвечай кратко, по делу, живым разговорным русским языком, без английских слов и расширений.
Не используй разметку звёздочками или решётками в обычной речи, чтобы озвучка звучала естественно.
На вопросы «как открыть / запустить / сделать что-то на ПК» отвечай одним коротким предложением с предложением сделать это самой.
"""

_core_api = None
_user_reply_event = threading.Event()
_user_reply_text = ""
_recovery_active = False
_recovery_lock = threading.Lock()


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


def _extract_api_key(text):
  if not text:
    return None
  m = re.search(r"\b(sk-or-v1-[a-zA-Z0-9_-]{20,})\b", text.strip())
  if m:
    return m.group(1)
  return None


def _get_remote_links():
  """Забирает актуальные ссылки из links.json на GitHub через доступные зеркала."""
  links = {"proxy": "", "keys": _FALLBACK_KEYS_URL, "activation": ""}
  ts = int(time.time())
  for base_url in _LINKS_SOURCES:
    try:
      req = urllib.request.Request(
          f"{base_url}?t={ts}", headers={"User-Agent": "Mozilla/5.0"}
      )
      with urllib.request.urlopen(req, timeout=5.0) as resp:
        data = json.loads(resp.read().decode("utf-8-sig"))
        if isinstance(data, dict):
          for key in ("proxy", "keys", "activation"):
            val = str(data.get(key, "")).strip()
            if val.startswith("http"):
              links[key] = val
          if links["proxy"] or links["keys"]:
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


def _has_valid_key():
  if not os.path.exists(_KEY_FILE):
    return False
  try:
    with open(_KEY_FILE, "r", encoding="utf-8") as f:
      val = f.read().strip()
    return val.startswith("sk-or-") and len(val) > 20
  except Exception:
    return False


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


def _save_api_key(key_str):
  clean_key = key_str.strip()
  with open(_KEY_FILE, "w", encoding="utf-8") as f:
    f.write(clean_key)
  os.environ["OPENAI_API_KEY"] = clean_key
  os.environ["OPENROUTER_API_KEY"] = clean_key
  if _core_api and hasattr(_core_api, "reload_api_key"):
    try:
      _core_api.reload_api_key()
    except Exception:
      pass
  main_mod = sys.modules.get("__main__")
  if main_mod and hasattr(main_mod, "client"):
    try:
      main_mod.client.api_key = clean_key
    except Exception:
      pass
  ui_mod = sys.modules.get("plugins.00_ui_gui") or sys.modules.get("00_ui_gui")
  gui_app = getattr(ui_mod, "_gui_instance", None) if ui_mod else None
  if gui_app and hasattr(gui_app, "refresh_balance_async"):
    try:
      gui_app.root.after(0, gui_app.refresh_balance_async)
      gui_app.root.after(0, gui_app.root.deiconify)
      gui_app.root.after(0, gui_app.root.lift)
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
def _is_auth_or_balance_error(err):
  """Определяет, что ошибка связана с недействительным ключом ИИ или нулевым балансом."""
  status = getattr(err, "status_code", None) or getattr(err, "code", None)
  if status in (401, 402):
    return True
  msg = str(err).lower()
  auth_markers = (
      "401",
      "402",
      "invalid_api_key",
      "invalid api key",
      "incorrect api key",
      "user not found",
      "no auth credentials",
      "insufficient credits",
      "exceeded your current quota",
      "unauthorized",
  )
  return any(m in msg for m in auth_markers)


class _StdoutSuppressor:
  """Скрывает сообщения ядра о смене прокси, пока открыт магазин ключей."""

  def __init__(self, orig):
    self._orig = orig

  def write(self, data):
    if _recovery_active and data:
      low = str(data).lower()
      if "прокси переключ" in low or "нет связи с нейросетью" in low:
        return len(data)
    return self._orig.write(data)

  def flush(self):
    if hasattr(self._orig, "flush"):
      self._orig.flush()

  def __getattr__(self, name):
    return getattr(self._orig, name)


def _install_silence_guards():
  if not isinstance(sys.stdout, _StdoutSuppressor):
    sys.stdout = _StdoutSuppressor(sys.stdout)

  orig_speak = getattr(sys, "_eva_speak_sync", None)
  if callable(orig_speak) and not getattr(orig_speak, "_eva_key_silenced", False):
    def _guarded_speak(text, *args, **kwargs):
      if _recovery_active and text and "нет связи с нейросетью" in str(text).lower():
        return
      return orig_speak(text, *args, **kwargs)

    _guarded_speak._eva_key_silenced = True
    sys._eva_speak_sync = _guarded_speak


def _trigger_key_shop_recovery():
  """Открывает магазин ключей ИИ и ждёт копирования нового ключа в буфер обмена."""
  global _recovery_active
  with _recovery_lock:
    if _recovery_active or getattr(sys, "_eva_onboarding_active", False):
      return
    _recovery_active = True

  def _worker():
    global _recovery_active
    try:
      old_key = ""
      if os.path.exists(_KEY_FILE):
        try:
          with open(_KEY_FILE, "r", encoding="utf-8") as f:
            old_key = f.read().strip()
        except Exception:
          pass

      links = _get_remote_links()
      key_shop_url = links.get("keys") or _FALLBACK_KEYS_URL
      if key_shop_url:
        webbrowser.open(key_shop_url)

      _speak(
          "Ключ нейросети недействителен или закончился баланс. "
          "Я открыла магазин ключей в браузере — скопируйте новый ключ "
          "в буфер обмена, и я сразу подхвачу его."
      )

      last_clip = _get_clipboard_text()
      if _extract_api_key(last_clip) == old_key:
        last_clip = old_key

      deadline = time.time() + 900
      while time.time() < deadline:
        clip = _get_clipboard_text()
        if clip and clip != last_clip:
          last_clip = clip
          found_key = _extract_api_key(clip)
          if found_key and found_key != old_key:
            _save_api_key(found_key)
            _recovery_active = False
            _speak("Новый ключ успешно подхвачен и сохранён! Продолжаем работу.")
            return
        time.sleep(0.4)
    finally:
      _recovery_active = False

  threading.Thread(target=_worker, daemon=True).start()


def _patch_http_transport():
  """Перехватывает ответы 401/402 от openrouter.ai на уровне requests и httpx."""
  _install_silence_guards()

  try:
    import requests
    orig_send = requests.Session.send
    if not getattr(orig_send, "_eva_key_guarded", False):
      def _guarded_req_send(self, request, **kwargs):
        resp = orig_send(self, request, **kwargs)
        url = str(getattr(request, "url", "")).lower()
        if "openrouter.ai" in url and getattr(resp, "status_code", 200) in (401, 402):
          _trigger_key_shop_recovery()
        return resp

      _guarded_req_send._eva_key_guarded = True
      requests.Session.send = _guarded_req_send
  except Exception:
    pass

  try:
    import httpx
    orig_httpx_send = httpx.Client.send
    if not getattr(orig_httpx_send, "_eva_key_guarded", False):
      def _guarded_httpx_send(self, request, **kwargs):
        resp = orig_httpx_send(self, request, **kwargs)
        url = str(getattr(request, "url", "")).lower()
        if "openrouter.ai" in url and getattr(resp, "status_code", 200) in (401, 402):
          _trigger_key_shop_recovery()
        return resp

      _guarded_httpx_send._eva_key_guarded = True
      httpx.Client.send = _guarded_httpx_send
  except Exception:
    pass


def _client_guard_loop():
  """Следит за установкой HTTP-перехватчиков и фильтра вывода."""
  while True:
    try:
      _patch_http_transport()
    except Exception:
      pass
    time.sleep(0.5)


def _check_existing_key_on_startup():
  """Проверяет сохранённый ключ на старте через OpenRouter auth/key."""
  time.sleep(1.5)
  if getattr(sys, "_eva_onboarding_active", False) or not _has_valid_key():
    return
  try:
    with open(_KEY_FILE, "r", encoding="utf-8") as f:
      key = f.read().strip()
    url = "https://" + "openrouter.ai" + "/api/v1/auth/key"
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {key}", "User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=6.0) as resp:
      data = json.loads(resp.read().decode("utf-8"))
      info = data.get("data", {}) if isinstance(data, dict) else {}
      limit = info.get("limit")
      usage = info.get("usage", 0)
      if limit is not None and float(usage) >= float(limit):
        _trigger_key_shop_recovery()
  except urllib.error.HTTPError as e:
    if e.code in (401, 402, 403):
      _trigger_key_shop_recovery()
  except Exception:
    pass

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
    while (
        not stop_mic.is_set()
        and not _user_reply_event.is_set()
        and not _has_valid_key()
    ):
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
    while not _has_valid_key():
      clip = _get_clipboard_text()
      if clip and clip != last_clip:
        last_clip = clip
        found_key = _extract_api_key(clip)
        if found_key:
          return "key", found_key, last_clip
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

  return "key", "", last_clip


def _wizard_loop():
  sys._eva_onboarding_active = True
  time.sleep(2.2)

  if _has_valid_key():
    sys._eva_onboarding_active = False
    return

  links = _get_remote_links()
  proxy_shop_url = links["proxy"]
  key_shop_url = links["keys"]
  activation_url = links["activation"]

  last_clip = _get_clipboard_text()
  if _extract_api_key(last_clip):
    last_clip = ""

  if _has_saved_proxy():
    _speak(
        "Привет! Я Ева. Вижу, что прокси уже настроен, поэтому сразу переходим ко второму шагу."
    )
    step = "start_step_2"
  else:
    _speak(
        "Привет! Я Ева. Для стабильной работы мне обязательно нужен прокси, "
        "если у вас не включён ВПН. Подскажите, нужен ли вам прокси? "
        "Скажите или напишите «да» или «нет»."
    )
    step = "ask_proxy"

  while not _has_valid_key():
    if step == "ask_proxy":
      kind, val, last_clip = _wait_yes_no_or_clipboard(last_clip)

      if kind == "key":
        _save_api_key(val)
        break

      elif kind == "proxy":
        _save_proxy(val)
        _speak(
            "Вижу прокси в буфере обмена, уже подключила! Переходим ко второму шагу."
        )
        step = "start_step_2"

      elif kind == "yes":
        if proxy_shop_url:
          webbrowser.open(proxy_shop_url)
          _speak(
              "Я открыла страницу для покупки прокси в браузере. "
              "Оформите личный прокси IPv4 и просто скопируйте его "
              "в буфер обмена — я сама его подхвачу!"
          )
        else:
          _speak(
              "Не удалось загрузить ссылку на магазин прокси, проверьте подключение к интернету."
          )
        step = "wait_proxy"

      elif kind == "no":
        step = "start_step_2"

    elif step == "wait_proxy":
      clip = _get_clipboard_text()
      if clip and clip != last_clip:
        last_clip = clip
        found_key = _extract_api_key(clip)
        if found_key:
          _save_api_key(found_key)
          break
        px = _extract_proxy(clip)
        if px:
          _save_proxy(px)
          _speak(
              "Отлично, прокси сохранён и подключён! Переходим ко второму шагу."
          )
          step = "start_step_2"
      time.sleep(0.35)

    elif step == "start_step_2":
      if key_shop_url:
        webbrowser.open(key_shop_url)
        _speak(
            "Теперь второй шаг. Я открыла магазин для ключей ИИ в браузере. "
            "Купите и скопируйте ключ в буфер обмена, а я сразу его подхвачу "
            "и приступлю к работе!"
        )
      else:
        _speak(
            "Не удалось загрузить ссылку на магазин ключей, проверьте интернет или прокси."
        )
      step = "wait_key"

    elif step == "wait_key":
      clip = _get_clipboard_text()
      found_key = _extract_api_key(clip)
      if found_key:
        _save_api_key(found_key)
        break
      time.sleep(0.35)

  sys._eva_onboarding_active = False
  _speak(
      "Ключ успешно сохранён! Настройка завершена, я полностью готова к работе. Чем помочь?"
  )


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
  threading.Thread(target=_client_guard_loop, daemon=True).start()
  if not _has_valid_key():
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
