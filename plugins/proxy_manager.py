import concurrent.futures
import ctypes
import ctypes.wintypes
import os
import re
import sys
import threading
import time
import httpx
import speech_recognition as sr

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
_CORE_REF = {}


def _parse_proxy_line(raw_line: str) -> str:
  s = raw_line.strip()
  if not s or s.startswith("#"):
    return ""

  m_url = re.search(
      r"((?:socks5h?|https?)://[^\s\"'<>]+)", s, flags=re.IGNORECASE
  )
  if m_url:
    return m_url.group(1)

  m_auth = re.search(
      r"\b(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5}):([^:\s]+):([^:\s]+)\b", s
  )
  if m_auth:
    ip, port, user, pwd = m_auth.groups()
    return f"socks5://{user}:{pwd}@{ip}:{port}"

  m_ip = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3}:\d{2,5})\b", s)
  if m_ip:
    return f"socks5://{m_ip.group(1)}"

  return ""


def _normalize_proxy_file():
  if not os.path.exists(PROXY_FILE):
    return
  try:
    with open(PROXY_FILE, "r", encoding="utf-8") as f:
      lines = f.readlines()

    changed = False
    new_lines = []
    for line in lines:
      s = line.strip()
      if s and not s.startswith("#"):
        parsed = _parse_proxy_line(s)
        if parsed and parsed != s:
          s = parsed
          changed = True
        new_lines.append(s + "\n")
      else:
        new_lines.append(line)

    if changed:
      with open(PROXY_FILE, "w", encoding="utf-8") as f:
        f.writelines(new_lines)

    main_mod = sys.modules.get("__main__")
    if main_mod and hasattr(main_mod, "PROXY_LIST"):
      for i, item in enumerate(main_mod.PROXY_LIST):
        if isinstance(item, str):
          parsed = _parse_proxy_line(item)
          if parsed:
            main_mod.PROXY_LIST[i] = parsed
  except Exception:
    pass


_normalize_proxy_file()


def on_ready(core: dict):
  global _CORE_REF
  _CORE_REF = core


def _get_core_proxy_list() -> list | None:
  if isinstance(_CORE_REF.get("PROXY_LIST"), list):
    return _CORE_REF["PROXY_LIST"]
  main_mod = sys.modules.get("__main__")
  if main_mod and isinstance(getattr(main_mod, "PROXY_LIST", None), list):
    return main_mod.PROXY_LIST
  return None


def _speak_local(text: str):
  speak_fn = _CORE_REF.get("speak_sync") or getattr(
      sys, "_eva_speak_sync", None
  )
  if speak_fn:
    try:
      speak_fn(text)
    except Exception:
      pass


def _read_clipboard_proxies() -> list[str]:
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

  result = []
  for line in text.splitlines():
    parsed = _parse_proxy_line(line)
    if parsed and parsed not in result:
      result.append(parsed)
  return result


def _apply_new_proxies(new_proxies: list[str], replace_all: bool = False):
  existing = []
  if not replace_all and os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#") and s not in new_proxies:
            existing.append(s)
    except Exception:
      pass

  new_list = new_proxies + existing

  try:
    with open(PROXY_FILE, "w", encoding="utf-8") as f:
      for item in new_list:
        f.write(item + "\n")
  except Exception as e:
    print(f"[Прокси] Ошибка записи файла: {e}")

  core_proxies = _get_core_proxy_list()
  if core_proxies is not None:
    core_proxies.clear()
    core_proxies.extend(new_list)
    if None not in core_proxies:
      core_proxies.append(None)

  if new_list:
    os.environ["EVA_ACTIVE_PROXY"] = new_list[0]
    print(
        f"[Прокси] Загружено адресов: {len(new_proxies)}. Активный: {new_list[0]}"
    )


def _clear_all_proxies():
  try:
    with open(PROXY_FILE, "w", encoding="utf-8") as f:
      f.write("# Список прокси очищен\n")
  except Exception:
    pass

  os.environ["EVA_ACTIVE_PROXY"] = ""
  core_proxies = _get_core_proxy_list()
  if core_proxies is not None:
    core_proxies.clear()
    core_proxies.append(None)
  print("[Прокси] Все прокси очищены (прямое соединение).")


def _switch_to_next_proxy() -> str:
  core_proxies = _get_core_proxy_list()
  if core_proxies and len(core_proxies) > 1:
    first = core_proxies.pop(0)
    core_proxies.append(first)
    active = core_proxies[0]
    os.environ["EVA_ACTIVE_PROXY"] = active or ""
    print(f"[Прокси] Переключено на: {active or 'прямое соединение'}")
    return active or "прямое соединение"
  return ""
def _ping_single_proxy(proxy_url: str) -> tuple[str, float | None]:
  t0 = time.perf_counter()
  try:
    with httpx.Client(proxy=proxy_url, timeout=5.0) as cl:
      r = cl.get("https://openrouter.ai" + "/api/v1/models")
      if r.status_code < 500:
        return proxy_url, round(time.perf_counter() - t0, 2)
  except Exception:
    pass
  return proxy_url, None


def _check_and_sort_proxies() -> str:
  """Проверяет все прокси, удаляет мёртвые и ставит самый быстрый первым."""
  candidates = []
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          p = _parse_proxy_line(line)
          if p and p not in candidates:
            candidates.append(p)
    except Exception:
      pass

  core_proxies = _get_core_proxy_list()
  if core_proxies:
    for p in core_proxies:
      if isinstance(p, str) and p not in candidates:
        candidates.append(p)

  if not candidates:
    return "Список прокси пуст, проверять нечего."

  print(f"[Прокси] Проверяю {len(candidates)} шт...")
  working = []
  dead_count = 0

  with concurrent.futures.ThreadPoolExecutor(
      max_workers=min(8, len(candidates))
  ) as pool:
    for p_url, dt in pool.map(_ping_single_proxy, candidates):
      if dt is not None:
        working.append((dt, p_url))
        print(f"  ✅ {p_url} — {dt:.2f} сек.")
      else:
        dead_count += 1
        print(f"  ❌ {p_url} — не отвечает (удалён)")

  working.sort(key=lambda x: x[0])
  sorted_urls = [u for _, u in working]

  try:
    with open(PROXY_FILE, "w", encoding="utf-8") as f:
      if sorted_urls:
        for u in sorted_urls:
          f.write(u + "\n")
      else:
        f.write("# Все проверенные прокси оказались нерабочими\n")
  except Exception:
    pass

  if core_proxies is not None:
    core_proxies.clear()
    core_proxies.extend(sorted_urls)
    core_proxies.append(None)

  main_mod = sys.modules.get("__main__")
  if main_mod and hasattr(main_mod, "_active_proxy_idx"):
    main_mod._active_proxy_idx = 0

  if not working:
    os.environ["EVA_ACTIVE_PROXY"] = ""
    return (
        "Ни один из проверенных прокси не ответил, нерабочие удалены. Добавь"
        " свежий прокси."
    )

  best_dt, best_url = working[0]
  os.environ["EVA_ACTIVE_PROXY"] = best_url
  print(f"[Прокси] Лучший канал: {best_url} ({best_dt:.2f} сек.)")

  return (
      f"Проверила прокси: рабочих {len(working)}, удалено нерабочих"
      f" {dead_count}. Включила самый быстрый со скоростью"
      f" {str(best_dt).replace('.', ' точка ')} секунды."
  )


def _handle_offline_proxy_command(recognized_text: str):
  low = recognized_text.lower()
  if "прокси" not in low:
    return

  if any(w in low for w in ("очисти", "удали", "сбрось")) and not any(
      w in low for w in ("проверь", "нерабочие", "мертвые", "мёртвые")
  ):
    _clear_all_proxies()
  elif any(w in low for w in ("добавь", "поставь", "загрузи", "вставь", "из буфера")):
    px_list = _read_clipboard_proxies()
    if px_list:
      replace = "замени" in low or "поставь" in low
      _apply_new_proxies(px_list, replace_all=replace)
  elif any(w in low for w in ("переключи", "смени", "следующий")):
    _switch_to_next_proxy()
  elif any(w in low for w in ("выключи", "отключи", "без прокси")):
    os.environ["EVA_ACTIVE_PROXY"] = ""
    core_proxies = _get_core_proxy_list()
    if core_proxies is not None:
      core_proxies.clear()
      core_proxies.append(None)


if not getattr(sr.Recognizer.recognize_google, "_proxy_hooked", False):
  _orig_recognize_google = sr.Recognizer.recognize_google

  def _hooked_recognize_google(self, audio_data, *args, **kwargs):
    text = _orig_recognize_google(self, audio_data, *args, **kwargs)
    if text:
      _handle_offline_proxy_command(text)
    return text

  _hooked_recognize_google._proxy_hooked = True
  sr.Recognizer.recognize_google = _hooked_recognize_google


def _has_real_api_key() -> bool:
  key_path = os.path.join(BASE_DIR, "API_KEY.txt")
  if not os.path.exists(key_path):
    return False
  try:
    with open(key_path, "r", encoding="utf-8") as f:
      content = f.read().strip()
      return content.startswith("sk-") and len(content) > 20
  except Exception:
    return False


def _hotkey_worker():
  user32 = ctypes.windll.user32
  if not user32.RegisterHotKey(None, 901, 0x0001 | 0x0002, 0x50):
    return
  msg = ctypes.wintypes.MSG()
  while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
    if msg.message == 0x0312 and msg.wParam == 901:
      px_list = _read_clipboard_proxies()
      if px_list:
        _apply_new_proxies(px_list, replace_all=False)
        if _has_real_api_key():
          _speak_local(
              f"Пр+окси доб+авлен из б+уфера, всег+о {len(px_list)}."
          )
      else:
        if _has_real_api_key():
          _speak_local("В б+уфере обм+ена не н+айден пр+окси.")
    user32.TranslateMessage(ctypes.byref(msg))
    user32.DispatchMessageW(ctypes.byref(msg))


if not getattr(sys, "_eva_proxy_hotkey_started", False):
  sys._eva_proxy_hotkey_started = True
  threading.Thread(target=_hotkey_worker, daemon=True).start()


def execute_tag(tag_name: str, arg: str = ""):
  if tag_name == "PROXY_CHECK":
    return _check_and_sort_proxies()
  elif tag_name == "PROXY_ADD":
    px_list = _read_clipboard_proxies()
    if px_list:
      _apply_new_proxies(px_list, replace_all=False)
      return True
    return False
  elif tag_name == "PROXY_SET":
    px_list = _read_clipboard_proxies()
    if px_list:
      _apply_new_proxies(px_list, replace_all=True)
      return True
    return False
  elif tag_name == "PROXY_NEXT":
    _switch_to_next_proxy()
    return True
  elif tag_name == "PROXY_CLEAR":
    _clear_all_proxies()
    return True
  elif tag_name == "PROXY_OFF":
    os.environ["EVA_ACTIVE_PROXY"] = ""
    core_proxies = _get_core_proxy_list()
    if core_proxies is not None:
      core_proxies.clear()
      core_proxies.append(None)
    return True
  return False
