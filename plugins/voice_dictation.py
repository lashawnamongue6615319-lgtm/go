import ctypes
from ctypes import wintypes
import os
import re
import sys
import threading
import time
import httpx
from openai import OpenAI
import speech_recognition as sr

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
KEY_FILE = os.path.join(BASE_DIR, "API_KEY.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
API_URL = "https://openrouter.ai" + "/api/v1"

PLUGIN_PROMPT_BLOCK = (
    "\n\nГОЛОСОВАЯ ПЕЧАТЬ КУРСОРОМ:\n"
    "- Если пользователь просит напечатать или написать конкретный текст"
    " («напечатай ...», «напиши ...», «напечатай пароль ...», «напиши пароль"
    " ...») — выведи СТРОГО ТОЛЬКО тег [DICTATION_ONCE: текст для печати] без"
    " единого слова от себя! Если пользователь сказал слово «пароль», сохрани"
    " его в начале текста (например: [DICTATION_ONCE: пароль 12345]).\n"
    "- Если пользователь просит включить постоянный голосовой ввод («печать"
    " курсором», «включи печать», «диктовка», «печатай под диктовку»,"
    " «голосовой ввод») — выведи СТРОГО ТОЛЬКО тег [DICTATION_START] без"
    " единого слова от себя!\n"
    "- Если пользователь просит печатать в рифму в строку («печать в рифму»,"
    " «диктовка в рифму», «пиши в рифму», «печатай рифмой») — выведи СТРОГО"
    " ТОЛЬКО тег [DICTATION_RHYME] без единого слова от себя!\n"
    "- Если пользователь просит печатать стихами столбиком («печать"
    " стихами», «пиши стихами», «режим стихи», «диктовка стихами») — выведи"
    " СТРОГО ТОЛЬКО тег [DICTATION_POEM] без единого слова от себя!\n"
    "- Если пользователь просит остановить диктовку («стоп печать», «выключи"
    " печать», «останови диктовку») — выведи СТРОГО ТОЛЬКО тег"
    " [DICTATION_STOP] без единого слова от себя!\n"
)


def _inject_prompt_rules() -> bool:
  if not os.path.exists(PROMPT_FILE):
    return False
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if (
        "[DICTATION_ONCE:" in content
        and "[DICTATION_STOP]" in content
        and "[DICTATION_POEM]" in content
    ):
      return True

    cleaned_lines = []
    skip_block = False
    for line in content.splitlines():
      if line.strip() == "ГОЛОСОВАЯ ПЕЧАТЬ КУРСОРОМ:":
        skip_block = True
        continue
      if skip_block and line.startswith("- "):
        continue
      skip_block = False
      if any(
          tag in line
          for tag in (
              "[DICTATION_START]",
              "[DICTATION_RHYME]",
              "[DICTATION_POEM]",
              "[DICTATION_STOP]",
              "[DICTATION_ONCE:",
          )
      ):
        continue
      cleaned_lines.append(line)

    base_text = "\n".join(cleaned_lines).rstrip()
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + PLUGIN_PROMPT_BLOCK)
    return True
  except Exception:
    return False


def _ensure_prompt_rules_worker():
  if _inject_prompt_rules():
    return
  for _ in range(60):
    time.sleep(2.0)
    if _inject_prompt_rules():
      return


threading.Thread(target=_ensure_prompt_rules_worker, daemon=True).start()

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56
VK_Z = 0x5A
VK_RETURN = 0x0D
KEYEVENTF_KEYUP = 0x0002

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE


def _get_clipboard() -> str:
  text = ""
  if user32.OpenClipboard(None):
    try:
      handle = user32.GetClipboardData(CF_UNICODETEXT)
      if handle:
        ptr = kernel32.GlobalLock(handle)
        if ptr:
          text = ctypes.wstring_at(ptr)
          kernel32.GlobalUnlock(handle)
    finally:
      user32.CloseClipboard()
  return text


def _set_clipboard(text: str):
  if not user32.OpenClipboard(None):
    return
  try:
    user32.EmptyClipboard()
    data = text.encode("utf-16-le") + b"\x00\x00"
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if h_mem:
      ptr = kernel32.GlobalLock(h_mem)
      if ptr:
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h_mem)
        user32.SetClipboardData(CF_UNICODETEXT, h_mem)
  finally:
    user32.CloseClipboard()


def _send_ctrl_key(vk_code: int):
  user32.keybd_event(VK_CONTROL, 0, 0, 0)
  user32.keybd_event(vk_code, 0, 0, 0)
  time.sleep(0.03)
  user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
  user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


def _paste_text_at_cursor(text: str):
  old_clip = _get_clipboard()
  _set_clipboard(text)
  time.sleep(0.04)
  _send_ctrl_key(VK_V)
  time.sleep(0.08)
  if old_clip:
    _set_clipboard(old_clip)


def _get_proxy() -> str | None:
  if "EVA_ACTIVE_PROXY" in os.environ:
    px = os.environ["EVA_ACTIVE_PROXY"].strip()
    return None if not px or px.lower() == "direct" else px
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#"):
            return None if s.lower() == "direct" else s
    except Exception:
      pass
  return None


def _rhyme_with_ai(phrase: str) -> str:
  if not os.path.exists(KEY_FILE):
    return phrase
  with open(KEY_FILE, "r", encoding="utf-8") as f:
    key = f.read().strip()
  if not key:
    return phrase

  models = (
      "deepseek/deepseek-v4.1-flash",
      "z-ai/glm-5.3-flash",
      "tencent/hy4-flash",
  )

  for model_name in models:
    http_cli = httpx.Client(proxy=_get_proxy(), timeout=8.0)
    client = OpenAI(
        api_key=key,
        base_url=API_URL,
        timeout=8.0,
        max_retries=0,
        http_client=http_cli,
    )
    try:
      resp = client.chat.completions.create(
          model=model_name,
          messages=(
              {
                  "role": "system",
                  "content": (
                      "Переделай фразу пользователя в ОДНО короткое,"
                      " лаконичное двустишие (ровно 2 строки) в рифму на"
                      " русском языке, максимально близко к исходным словам"
                      " без лишней воды. Верни ТОЛЬКО 2 строки."
                  ),
              },
              {"role": "user", "content": phrase},
          ),
          temperature=0.75,
          max_tokens=500,
          extra_body={"reasoning": {"effort": "none"}},
      )
      first = next(iter(resp.choices), None)
      if first and first.message and first.message.content:
        result = first.message.content.strip()
        if result:
          return result
    except Exception as e:
      print(f"[Рифма {model_name}]: {e}", flush=True)
    finally:
      client.close()
      http_cli.close()
  return phrase
_dictating = False
_stop_event = threading.Event()
_write_mode = "normal"
_dictation_thread_id = None

_stop_phrases = (
    "стоп печать",
    "стоп диктовка",
    "хватит печатать",
    "закончи печать",
    "останови печать",
    "выключи печать",
    "отключи печать",
    "прекрати печать",
)

_orig_sr_listen = sr.Recognizer.listen


def _guarded_sr_listen(self, source, timeout=None, phrase_time_limit=None):
  if _dictating and threading.get_ident() != _dictation_thread_id:
    while _dictating and not _stop_event.is_set():
      time.sleep(0.25)
    raise sr.WaitTimeoutError("Dictation finished")
  return _orig_sr_listen(
      self, source, timeout=timeout, phrase_time_limit=phrase_time_limit
  )


sr.Recognizer.listen = _guarded_sr_listen


def _is_stop_command(phrase: str) -> bool:
  cleaned = re.sub(r"[^\w\sа-яё]", " ", phrase.lower())
  cleaned = re.sub(r"\s+", " ", cleaned).strip()
  return any(cmd in cleaned for cmd in _stop_phrases)


def _prepare_output_text(
    raw: str, capitalize_next: bool
) -> tuple[str, bool, bool]:
  text = raw.strip()
  if re.match(r"^(?:мой\s+)?пароль(?:\s*[:\-]\s*|\s+)", text, flags=re.IGNORECASE):
    pwd = re.sub(
        r"^(?:мой\s+)?пароль(?:\s*[:\-]\s*|\s+)", "", text, flags=re.IGNORECASE
    )
    pwd = re.sub(r"\s+", "", pwd).strip()
    return pwd, False, True

  replacements = (
      (r"\bвопросительный знак\b", "?"),
      (r"\bвосклицательный знак\b", "!"),
      (r"\bточка\b", "."),
      (r"\bзапятая\b", ","),
      (r"\bдвоеточие\b", ":"),
      (r"\bтире\b", " — "),
  )
  for pattern, symbol in replacements:
    text = re.sub(pattern, symbol, text, flags=re.IGNORECASE)

  text = re.sub(r"\s+([.,!?:])", r"\1", text)

  def _cap_after_end(match):
    return match.group(1) + match.group(2) + match.group(3).upper()

  text = re.sub(r"([.!?])(\s+)([а-яёa-z])", _cap_after_end, text)

  if text:
    if capitalize_next:
      text = text[0].upper() + text[1:]
    else:
      text = text[0].lower() + text[1:]

  next_cap = bool(re.search(r"[.!?]\s*$", text))
  return text, next_cap, False


def _speak_notify(text: str):
  main_mod = sys.modules.get("__main__")
  speak_fn = getattr(main_mod, "speak_sync", None) if main_mod else None
  if callable(speak_fn):
    try:
      speak_fn(text)
    except Exception:
      pass


def _dictation_worker():
  global _dictating, _write_mode, _dictation_thread_id
  my_id = threading.get_ident()
  _dictation_thread_id = my_id
  _stop_event.clear()

  prev_mic_state = os.environ.get("EVA_MIC_OFF", "0")
  os.environ["EVA_MIC_OFF"] = "1"

  main_mod = sys.modules.get("__main__")
  orig_speak = getattr(main_mod, "speak_sync", None) if main_mod else None
  if main_mod and orig_speak:
    main_mod.speak_sync = lambda text: None

  labels = {
      "normal": "Печать курсором",
      "rhyme": "Печать в рифму",
      "poem": "Печать стихами",
  }
  mode_label = labels.get(_write_mode, "Печать курсором")
  print(
      f"⌨️ Режим «{mode_label}» включён (Ева спит, выход — «стоп печать»)...",
      flush=True,
  )

  time.sleep(1.5)

  recognizer = sr.Recognizer()
  recognizer.pause_threshold = 1.2
  recognizer.non_speaking_duration = 0.6
  recognizer.dynamic_energy_threshold = True

  capitalize_next = True
  last_speech_time = time.time()

  try:
    with sr.Microphone() as source:
      recognizer.adjust_for_ambient_noise(source, duration=0.4)
      print("⌨️ Микрофон готов — диктуйте текст...", flush=True)
      while _dictating and not _stop_event.is_set():
        try:
          audio = recognizer.listen(source, timeout=1.5, phrase_time_limit=12.0)
          if _stop_event.is_set() or not _dictating:
            break

          phrase = recognizer.recognize_google(audio, language="ru-RU").strip()
          if not phrase:
            continue

          if _is_stop_command(phrase):
            print(f"⌨️ Режим «{mode_label}» остановлен.", flush=True)
            break

          once_match = re.match(
              r"^(?:ева[,\s]+)?(?:напечатай|напиши)\s+(.+)$",
              phrase,
              flags=re.IGNORECASE,
          )
          if once_match:
            target = once_match.group(1).strip()
            formatted, _, is_pwd = _prepare_output_text(target, True)
            if formatted and not _stop_event.is_set():
              _paste_text_at_cursor(formatted if is_pwd else formatted + " ")
              print(
                  f"⌨️ Одноразово напечатано: {formatted} (режим печати"
                  " отключён)",
                  flush=True,
              )
            break

          now = time.time()
          if now - last_speech_time > 20.0:
            capitalize_next = True
          last_speech_time = now

          low = re.sub(r"[^\w\sа-яё]", "", phrase.lower()).strip()

          if low in ("новая строка", "абзац", "энтер"):
            user32.keybd_event(VK_RETURN, 0, 0, 0)
            user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
            capitalize_next = True
            continue

          if low in ("отмена", "удали последнее", "стереть"):
            _send_ctrl_key(VK_Z)
            continue

          if _write_mode == "poem":
            poem = _rhyme_with_ai(phrase)
            if not _stop_event.is_set():
              _paste_text_at_cursor(poem + "\n")
              print(f"📜 Напечатано стихами:\n{poem}", flush=True)
          elif _write_mode == "rhyme":
            rhymed = re.sub(r"\s*\n+\s*", " ", _rhyme_with_ai(phrase)).strip()
            if not _stop_event.is_set():
              _paste_text_at_cursor(rhymed + " ")
              print(f"✍️ Напечатано в рифму: {rhymed}", flush=True)
          else:
            formatted, capitalize_next, is_pwd = _prepare_output_text(
                phrase, capitalize_next
            )
            if not _stop_event.is_set():
              _paste_text_at_cursor(formatted if is_pwd else formatted + " ")
              print(f"⌨️ Напечатано: {formatted}", flush=True)

        except sr.WaitTimeoutError:
          continue
        except sr.UnknownValueError:
          continue
        except Exception as e:
          print(f"[Ошибка печати курсором]: {e}", flush=True)
          time.sleep(0.3)
  except Exception as e:
    print(f"[Ошибка доступа к микрофону при печати]: {e}", flush=True)
  finally:
    if _dictation_thread_id == my_id:
      _dictating = False
      _stop_event.set()
      _write_mode = "normal"
      _dictation_thread_id = None
      if main_mod and orig_speak:
        main_mod.speak_sync = orig_speak
      os.environ["EVA_MIC_OFF"] = prev_mic_state
      if main_mod and orig_speak:
        orig_speak("Печать завершена, я снова на связи.")


def execute_tag(tag_name: str, arg: str = ""):
  global _dictating, _write_mode
  tag_to_mode = {
      "DICTATION_START": "normal",
      "DICTATION_RHYME": "rhyme",
      "DICTATION_POEM": "poem",
  }
  if tag_name == "DICTATION_ONCE":
    _stop_event.set()
    _dictating = False
    raw_text = arg.strip()
    if raw_text:
      formatted, _, is_pwd = _prepare_output_text(raw_text, True)
      if formatted:
        _paste_text_at_cursor(formatted if is_pwd else formatted + " ")
        print(f"⌨️ Напечатано: {formatted}", flush=True)
        _speak_notify("Напечатала.")
    return True

  if tag_name in tag_to_mode:
    if not _dictating:
      _write_mode = tag_to_mode[tag_name]
      _dictating = True
      _stop_event.clear()
      threading.Thread(target=_dictation_worker, daemon=True).start()
    return True

  if tag_name == "DICTATION_STOP":
    _stop_event.set()
    _dictating = False
    return True

  return False
