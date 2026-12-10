import ctypes
import datetime
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.txt")

URL_YANDEX = "https://ya.ru" + "/search/?text="
URL_GOOGLE = "https://google.com" + "/search?q="
URL_DUCK = "https://duckduckgo.com" + "/?q="
URL_BING = "https://bing.com" + "/search?q="
URL_YT_SEARCH = "https://youtube.com" + "/results?search_query="
URL_YT_WATCH = "https://youtube.com" + "/watch?v="

SEARCH_ENGINES = {
    "google": ("Google", URL_GOOGLE),
    "гугл": ("Google", URL_GOOGLE),
    "yandex": ("Яндекс", URL_YANDEX),
    "яндекс": ("Яндекс", URL_YANDEX),
    "duckduckgo": ("DuckDuckGo", URL_DUCK),
    "дакдакго": ("DuckDuckGo", URL_DUCK),
    "bing": ("Bing", URL_BING),
    "бинг": ("Bing", URL_BING),
}

MUSIC_MIXES_NIGHT = [
    "lofi hip hop radio beats to relax study to",
    "synthwave chillwave night drive mix",
    "deep house chill lounge music mix",
    "ambient space music for night",
]

MUSIC_MIXES_DAY = [
    "best upbeat pop rock hits mix",
    "energetic electronic house music mix",
    "indie pop chill playlist",
    "instrumental focus music mix",
]

KNOWN_SITES = {
    "ютуб": "https://youtube.com" + "/",
    "ютуби": "https://youtube.com" + "/",
    "youtube": "https://youtube.com" + "/",
    "рутуб": "https://rutube.ru" + "/",
    "rutube": "https://rutube.ru" + "/",
    "вк": "https://vk.com" + "/",
    "вконтакте": "https://vk.com" + "/",
    "телеграм": "https://telegram.org" + "/",
    "telegram": "https://telegram.org" + "/",
    "яндекс": "https://ya.ru" + "/",
    "гугл": "https://google.com" + "/",
    "почта": "https://yandex.ru" + "/",
    "кинопоиск": "https://kinopoisk.ru" + "/",
    "озон": "https://ozon.ru" + "/",
    "ozon": "https://ozon.ru" + "/",
    "вайлдберриз": "https://wildberries.ru" + "/",
    "вб": "https://wildberries.ru" + "/",
    "дзен": "https://dzen.ru" + "/",
    "авито": "https://avito.ru" + "/",
    "погода": "https://yandex.ru" + "/pogoda/",
    "переводчик": "https://yandex.ru" + "/",
    "карты": "https://yandex.ru" + "/maps/",
}

SKILL_HELP = (
    "🌐 БРАУЗЕР И YOUTUBE",
    [
        (
            "• «Ева, найди в гугле / в яндексе погоду» — поиск в выбранной"
            " поисковой системе."
        ),
        (
            "• «Ева, поиск по умолчанию Гугл / Яндекс» — смена основного"
            " поисковика."
        ),
        "• «Ева, открой ВКонтакте / Кинопоиск / Озон» — быстрый запуск сайтов.",
        "• «Ева, найди на ютубе обзор нового айфона» — поиск роликов.",
        "• «Ева, включи музыку на ютубе» — подбор и запуск музыки.",
        (
            "• «Ева, следующий трек / поменяй / не включается» — запуск"
            " следующего видео в той же вкладке."
        ),
        (
            "• «Ева, пауза / перемотай вперёд / полный экран» — управление"
            " плеером."
        ),
    ],
)

_LAST_YT_IDS = []
_LAST_YT_QUERY = ""


def _fix_yt_typo(text: str) -> str:
  return re.sub(r"\bютуби\b", "ютубе", text, flags=re.IGNORECASE)


def _inject_prompt_rules() -> bool:
  if not os.path.exists(PROMPT_FILE):
    return False
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if "YT_PLAY_V6" in content:
      return True

    cleaned_lines = []
    skip_block = False
    for line in content.splitlines():
      if line.strip().startswith("БРАУЗЕР И YOUTUBE:"):
        skip_block = True
        continue
      if skip_block and line.startswith("- "):
        continue
      skip_block = False
      if any(
          t in line
          for t in (
              "[WEB_SEARCH:",
              "[WEB_ENGINE:",
              "[WEB_OPEN:",
              "[YT_SEARCH:",
              "[YT_PLAY:",
              "[YT_SAME:",
              "[YT_CONTROL:",
          )
      ):
        continue
      cleaned_lines.append(line)

    base_text = "\n".join(cleaned_lines).rstrip()
    rules = (
        "\n\nБРАУЗЕР И YOUTUBE: <!-- YT_PLAY_V6 -->\n"
        "- Слово «ютуби» воспринимай как «ютубе».\n"
        "- Поиск в интернете («найди ...», «посмотри ... в гугле/яндексе»,"
        " «погугли ...»): если пользователь указал поисковик (Google/Гугл,"
        " Яндекс/Yandex, Bing, DuckDuckGo), ОБЯЗАТЕЛЬНО укажи его перед"
        " вертикальной чертой: [WEB_SEARCH: google | чистый запрос] или"
        " [WEB_SEARCH: yandex | чистый запрос]. Если поисковик не назван,"
        " пиши [WEB_SEARCH: чистый запрос]. Скажи «Ищу».\n"
        "- Сменить поисковик по умолчанию («ищи всегда в гугле», «поставь поиск"
        " яндекс») — выведи тег [WEB_ENGINE: google] или [WEB_ENGINE: yandex]"
        " и скажи «Поисковик изменён».\n"
        "- Открыть конкретный сайт («открой ютуб/вк/озон/сайт ...» БЕЗ запроса"
        " видео или музыки) — выведи тег [WEB_OPEN: название или адрес] и"
        " скажи «Открываю».\n"
        "- Найти список видео на YouTube («найди на ютубе ...») — выведи тег"
        " [YT_SEARCH: запрос] и скажи «Ищу на Ютубе».\n"
        "- Включить/поставить видео, клип или музыку на YouTube («включи"
        " музыку на ютубе», «включи любой трек», «поставь музыку») — выведи тег"
        " [YT_PLAY: поисковый запрос] и скажи «Включаю». Если пользователь не"
        " назвал конкретный трек, придумай короткий поисковый запрос на свой"
        " вкус.\n"
        "- Управление видео и переключение треков («следующий трек»,"
        " «следующее видео», «поменяй музыку», «не включается», «другой трек»,"
        " «пауза», «продолжить», «перемотай вперёд/назад», «полный экран»,"
        " «без звука», «громче», «тише», «закрой вкладку») — выведи тег"
        " [YT_CONTROL: команда] и скажи «Переключаю» или «Готово».\n"
        "- Включить, поставить или сменить жанр/настроение музыки на YouTube"
        " («включи музыку на ютубе», «включи любой трек», «включи повеселее»,"
        " «поставь бодрую музыку», «смени на рок») — ОБЯЗАТЕЛЬНО выведи тег"
        " [YT_PLAY: новый поисковый запрос] и коротко скажи что включаешь.\n"
        "- Включить новое видео на YouTube в НОВОЙ вкладке — выведи тег"
        " [YT_PLAY: поисковый запрос].\n"
        "- Заменить видео/музыку в ТЕКУЩЕЙ вкладке YouTube (без открытия"
        " новой вкладки) — выведи тег [YT_SAME: поисковый запрос].\n"
    )
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + rules)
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

VK_CODES = {
    "enter": 0x0D,
    "space": 0x20,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "c": 0x43,
    "f": 0x46,
    "i": 0x49,
    "j": 0x4A,
    "k": 0x4B,
    "l": 0x4C,
    "m": 0x4D,
    "n": 0x4E,
    "p": 0x50,
    "t": 0x54,
    "v": 0x56,
    "w": 0x57,
    "oem_comma": 0xBC,
    "oem_period": 0xBE,
}


def _get_default_engine() -> str:
  if os.path.exists(KNOWLEDGE_FILE):
    try:
      with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
        for line in reversed(f.readlines()):
          low = line.strip().lower()
          if "поисковик по умолчанию" in low:
            for key in SEARCH_ENGINES:
              if key in low:
                return key
    except Exception:
      pass
  return "yandex"


def _set_default_engine(engine_raw: str) -> bool:
  low = engine_raw.strip().lower()
  for key, (label, _) in SEARCH_ENGINES.items():
    if key in low:
      try:
        lines = []
        if os.path.exists(KNOWLEDGE_FILE):
          with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
            for line in f:
              if "поисковик по умолчанию" not in line.lower():
                lines.append(line.rstrip("\n"))
        lines.append(f"Поисковик по умолчанию: {label}")
        with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
          f.write("\n".join(lines).strip() + "\n")
        print(
            f"🧠 Ева обновила память: Поисковик по умолчанию: {label}",
            flush=True,
        )
        return True
      except Exception:
        return False
  return False


def _open_new_tab(url: str):
  try:
    os.startfile(url)
  except Exception:
    webbrowser.open(url, new=2)


def _send_key(vk: int, shift: bool = False, ctrl: bool = False, alt: bool = False):
  KEYEVENTF_KEYUP = 0x0002
  if shift:
    user32.keybd_event(VK_CODES["shift"], 0, 0, 0)
  if ctrl:
    user32.keybd_event(VK_CODES["ctrl"], 0, 0, 0)
  if alt:
    user32.keybd_event(VK_CODES["alt"], 0, 0, 0)

  time.sleep(0.03)
  user32.keybd_event(vk, 0, 0, 0)
  time.sleep(0.04)
  user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
  time.sleep(0.03)

  if alt:
    user32.keybd_event(VK_CODES["alt"], 0, KEYEVENTF_KEYUP, 0)
  if ctrl:
    user32.keybd_event(VK_CODES["ctrl"], 0, KEYEVENTF_KEYUP, 0)
  if shift:
    user32.keybd_event(VK_CODES["shift"], 0, KEYEVENTF_KEYUP, 0)


def _set_clipboard_text(text: str):
  GMEM_MOVEABLE = 0x0002
  CF_UNICODETEXT = 13
  kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
  kernel32.GlobalAlloc.restype = ctypes.c_void_p
  kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
  kernel32.GlobalLock.restype = ctypes.c_void_p
  kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
  user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]

  if user32.OpenClipboard(None):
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


def _focus_browser_window() -> bool:
  target_hwnd = 0
  browser_keywords = (
      "chrome",
      "edge",
      "yandex",
      "яндекс",
      "firefox",
      "opera",
      "brave",
  )

  EnumWindowsProc = ctypes.WINFUNCTYPE(
      ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p
  )

  def callback(hwnd, _):
    nonlocal target_hwnd
    if not user32.IsWindowVisible(hwnd):
      return True
    length = user32.GetWindowTextLengthW(hwnd)
    if length > 0:
      buf = ctypes.create_unicode_buffer(length + 1)
      user32.GetWindowTextW(hwnd, buf, length + 1)
      title = buf.value.lower()
      if any(k in title for k in browser_keywords):
        target_hwnd = hwnd
        return False
    return True

  user32.EnumWindows(EnumWindowsProc(callback), 0)
  if target_hwnd:
    if user32.IsIconic(target_hwnd):
      user32.ShowWindow(target_hwnd, 9)
    user32.SetForegroundWindow(target_hwnd)
    time.sleep(0.15)
    return True
  return False


def _open_in_same_tab(url: str) -> bool:
  if not _focus_browser_window():
    _open_new_tab(url)
    return False
  _set_clipboard_text(url)
  _send_key(VK_CODES["l"], ctrl=True)
  time.sleep(0.08)
  _send_key(VK_CODES["v"], ctrl=True)
  time.sleep(0.08)
  _send_key(VK_CODES["enter"])
  return True


def _get_proxy_handler():
  px = os.environ.get("EVA_ACTIVE_PROXY", "").strip()
  if not px or px.lower() == "direct":
    return urllib.request.ProxyHandler({})
  return urllib.request.ProxyHandler({"http": px, "https": px})


def _search_yt_video_ids(query: str) -> list:
  try:
    encoded = urllib.parse.quote_plus(query)
    url = URL_YT_SEARCH + encoded
    opener = urllib.request.build_opener(_get_proxy_handler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        },
    )
    with opener.open(req, timeout=8) as resp:
      html = resp.read().decode("utf-8", errors="ignore")

    ids = re.findall(r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})"', html)
    if not ids:
      ids = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)

    return list(dict.fromkeys(ids))
  except Exception:
    return []


def _auto_play_after_open(delay: float = 3.2):
  time.sleep(delay)
  _send_key(VK_CODES["k"])
def _handle_web_search(query: str):
  q = _fix_yt_typo(query.strip(" -—–:.,!?\"'"))
  if not q:
    return "Не указан поисковый запрос."

  selected_key = None
  clean_q = q

  if "|" in q:
    left, right = q.split("|", 1)
    eng_raw = left.strip().lower()
    clean_q = right.strip()
    for k in SEARCH_ENGINES:
      if k in eng_raw:
        selected_key = k
        break
  else:
    low = q.lower()
    if any(
        w in low
        for w in ("в гугле", "через гугл", "в google", "через google", "погугли")
    ):
      selected_key = "google"
    elif any(
        w in low
        for w in ("в яндексе", "через яндекс", "в yandex", "через yandex")
    ):
      selected_key = "yandex"
    elif any(w in low for w in ("в бинге", "в bing")):
      selected_key = "bing"
    elif any(w in low for w in ("duckduckgo", "дакдакго")):
      selected_key = "duckduckgo"

    clean_q = re.sub(
        r"^(?:(?:в|через)\s+(?:гугле|гугл|google|яндексе|яндекс|yandex|бинге|bing|duckduckgo|дакдакго|интернете|сети)|погугли)\s+",
        "",
        clean_q,
        flags=re.IGNORECASE,
    ).strip()
    clean_q = re.sub(
        r"\s+(?:в|через)\s+(?:гугле|гугл|google|яндексе|яндекс|yandex|бинге|bing|duckduckgo|дакдакго|интернете|сети)$",
        "",
        clean_q,
        flags=re.IGNORECASE,
    ).strip()

  if not clean_q:
    clean_q = q

  if not selected_key:
    selected_key = _get_default_engine()

  label, base_url = SEARCH_ENGINES.get(selected_key, ("Яндекс", URL_YANDEX))
  encoded = urllib.parse.quote_plus(clean_q)
  _open_new_tab(base_url + encoded)
  print(f"🌐 Ищу в {label}: {clean_q}", flush=True)
  return True


def _handle_web_open(target: str):
  raw = _fix_yt_typo(target.strip(" -—–:.,!?\"'"))
  if not raw:
    return "Не указан сайт."
  low = raw.lower()
  for name, link in KNOWN_SITES.items():
    if low == name or low.endswith(" " + name):
      _open_new_tab(link)
      print(f"🌐 Открываю сайт: {name}", flush=True)
      return True
  domain_match = re.search(r"([a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s]*)?)", low)
  if domain_match:
    url = domain_match.group(1)
    if not url.startswith("http"):
      url = "https://" + url
    _open_new_tab(url)
    print(f"🌐 Открываю: {url}", flush=True)
    return True
  _, base_url = SEARCH_ENGINES.get(_get_default_engine(), ("Яндекс", URL_YANDEX))
  _open_new_tab(base_url + urllib.parse.quote_plus(raw))
  print(f"🌐 Ищу: {raw}", flush=True)
  return True


def _handle_yt_search(query: str):
  q = _fix_yt_typo(query.strip(" -—–:.,!?\"'"))
  if not q:
    _open_new_tab(KNOWN_SITES["youtube"])
    return True
  _open_new_tab(URL_YT_SEARCH + urllib.parse.quote_plus(q))
  print(f"🎬 Поиск на Ютубе: {q}", flush=True)
  return True


def _handle_yt_play(query: str, same_tab: bool = False):
  global _LAST_YT_IDS, _LAST_YT_QUERY
  q = _fix_yt_typo(query.strip(" -—–:.,!?\"'"))
  low = q.lower()

  if not q or low in (
      "музыка",
      "музыку",
      "трек",
      "песню",
      "что-нибудь",
      "на твой вкус",
      "любую музыку",
      "любой трек",
  ):
    hour = datetime.datetime.now().hour
    pool = MUSIC_MIXES_NIGHT if (hour >= 22 or hour < 6) else MUSIC_MIXES_DAY
    q = random.choice(pool)

  ids = _search_yt_video_ids(q)
  if ids:
    first_id = ids.pop(0)
    _LAST_YT_IDS = ids
    _LAST_YT_QUERY = q
    watch_url = URL_YT_WATCH + first_id
    if same_tab:
      _open_in_same_tab(watch_url)
    else:
      _open_new_tab(watch_url)
    threading.Thread(
        target=_auto_play_after_open, args=(3.2,), daemon=True
    ).start()
    print(f"🎬 Включаю на Ютубе: {q}", flush=True)
    return True

  search_url = URL_YT_SEARCH + urllib.parse.quote_plus(q)
  if same_tab:
    _open_in_same_tab(search_url)
  else:
    _open_new_tab(search_url)
  print(f"🎬 Открыла поиск Ютуба: {q}", flush=True)
  return True


def _play_next_in_same_tab():
  if _LAST_YT_IDS:
    next_id = _LAST_YT_IDS.pop(0)
    _open_in_same_tab(URL_YT_WATCH + next_id)
    threading.Thread(
        target=_auto_play_after_open, args=(3.2,), daemon=True
    ).start()
    print("⏭️ Переключила на следующее видео в этой же вкладке.", flush=True)
    return True

  if _LAST_YT_QUERY:
    return _handle_yt_play(_LAST_YT_QUERY, same_tab=True)

  _focus_browser_window()
  _send_key(VK_CODES["n"], shift=True)
  print("⏭️ Переключила дальше.", flush=True)
  return True


def _handle_yt_control(action: str):
  low = action.lower().strip()

  if any(
      w in low
      for w in (
          "следующ",
          "дальше",
          "некст",
          "next",
          "поменяй",
          "не включа",
          "не игра",
          "друг",
          "замени",
      )
  ):
    return _play_next_in_same_tab()

  _focus_browser_window()

  if any(
      w in low
      for w in (
          "пауз",
          "стоп",
          "останови",
          "продолж",
          "плей",
          "play",
          "pause",
          "играй",
      )
  ):
    _send_key(VK_CODES["k"])
    return True

  if any(w in low for w in ("предыдущ", "назад трек", "прошл", "prev")):
    _send_key(VK_CODES["p"], shift=True)
    return True

  if any(
      w in low
      for w in ("вперед", "вперёд", "перемотай вперед", "перемотай вперёд")
  ):
    steps = 3 if "30" in low else (2 if "20" in low else 1)
    for _ in range(steps):
      _send_key(VK_CODES["l"])
      time.sleep(0.05)
    return True

  if any(w in low for w in ("назад", "отмотай", "перемотай назад")):
    steps = 3 if "30" in low else (2 if "20" in low else 1)
    for _ in range(steps):
      _send_key(VK_CODES["j"])
      time.sleep(0.05)
    return True

  if any(
      w in low
      for w in ("полный экран", "разверни", "на весь экран", "fullscreen")
  ):
    _send_key(VK_CODES["f"])
    return True

  if any(w in low for w in ("театр", "широк")):
    _send_key(VK_CODES["t"])
    return True

  if any(w in low for w in ("мини", "сверни плеер")):
    _send_key(VK_CODES["i"])
    return True

  if any(
      w in low
      for w in ("без звука", "выключи звук", "включи звук", "мут", "mute")
  ):
    _send_key(VK_CODES["m"])
    return True

  if any(w in low for w in ("громче", "прибавь")):
    for _ in range(3):
      _send_key(VK_CODES["up"])
      time.sleep(0.04)
    return True

  if any(w in low for w in ("тише", "убавь")):
    for _ in range(3):
      _send_key(VK_CODES["down"])
      time.sleep(0.04)
    return True

  if any(w in low for w in ("субтитр", "титры")):
    _send_key(VK_CODES["c"])
    return True

  if any(w in low for w in ("быстрее", "ускорь")):
    _send_key(VK_CODES["oem_period"], shift=True)
    return True

  if any(w in low for w in ("медленнее", "замедли")):
    _send_key(VK_CODES["oem_comma"], shift=True)
    return True

  if any(w in low for w in ("закрой вкладку", "закрыть вкладку")):
    _send_key(VK_CODES["w"], ctrl=True)
    return True

  return True


def execute_tag(tag_name: str, arg: str = ""):
  if tag_name == "WEB_SEARCH":
    return _handle_web_search(arg)
  if tag_name == "WEB_ENGINE":
    return _set_default_engine(arg)
  if tag_name == "WEB_OPEN":
    return _handle_web_open(arg)
  if tag_name == "YT_SEARCH":
    return _handle_yt_search(arg)
  if tag_name == "YT_PLAY":
    return _handle_yt_play(arg, same_tab=False)
  if tag_name == "YT_SAME":
    return _handle_yt_play(arg, same_tab=True)
  if tag_name == "YT_CONTROL":
    return _handle_yt_control(arg)
  return False


print("🌐 Модуль браузера и YouTube подключён.", flush=True)
