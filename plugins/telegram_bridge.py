import asyncio
import ctypes
import io
import os
import re
import sys
import threading
import time
import webbrowser
import httpx

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.txt")
API_KEY_FILE = os.path.join(BASE_DIR, "API_KEY.txt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
LEARNED_FILE = os.path.join(BASE_DIR, "learned_skills.txt")

LEGACY_TG_TOKEN_FILE = os.path.join(BASE_DIR, "TG_BOT_TOKEN.txt")
LEGACY_TG_OWNER_FILE = os.path.join(BASE_DIR, "tg_owner.txt")

TG_PREFIX = "[СООБЩЕНИЕ ИЗ TELEGRAM]:"
PC_PREFIX = "[СООБЩЕНИЕ НАПРЯМУЮ С ПК (ГОЛОС ИЛИ ЧАТ ОКНА)]:"

_BRIDGE_RUNNING = False
_STATE_LOCK = threading.Lock()

SKILL_HELP = (
    "📱 ТЕЛЕГРАМ-МОСТ",
    [
        "• «Как подключить Телеграм» — откроет БотФазер или подскажет статус",
        "• «Сохрани токен Телеграм» — берёт токен бота из буфера обмена",
        "• «Отправь в Телеграм текст» — шлёт сообщение владельцу в Телеграм",
        "• «Скинь скриншот в Телеграм» — делает снимок экрана и шлёт в Телеграм",
        "• Команды из Телеграма — выполняются на компьютере",
    ],
)

PROMPT_BLOCK_START = "# === TELEGRAM_BRIDGE_RULES ==="
PROMPT_BLOCK_END = "# === END_TELEGRAM_BRIDGE_RULES ==="


def _speak_status(text: str):
  speak_fn = getattr(sys, "_eva_speak_sync", None)
  if speak_fn and text:
    try:
      speak_fn(text)
    except Exception:
      pass


def _read_first_line(path: str) -> str:
  if not os.path.exists(path):
    return ""
  try:
    with open(path, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return s
  except Exception:
    pass
  return ""


def _get_knowledge_value(prefix: str) -> str:
  if not os.path.exists(KNOWLEDGE_FILE):
    return ""
  try:
    with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s.startswith(prefix):
          return s[len(prefix) :].strip()
  except Exception:
    pass
  return ""


def _set_knowledge_value(prefix: str, value: str):
  with _STATE_LOCK:
    lines = []
    if os.path.exists(KNOWLEDGE_FILE):
      try:
        with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
          lines = f.readlines()
      except Exception:
        lines = []

    new_lines = [l for l in lines if not l.strip().startswith(prefix)]
    if value:
      if new_lines and not new_lines[-1].endswith("\n"):
        new_lines[-1] += "\n"
      new_lines.append(f"{prefix} {value}\n")

    try:
      with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
        f.writelines(new_lines)
    except Exception:
      pass


def _get_clean_tg_token() -> str:
  raw = _get_knowledge_value("TG_BOT_TOKEN:")
  if not raw and os.path.exists(LEGACY_TG_TOKEN_FILE):
    raw = _read_first_line(LEGACY_TG_TOKEN_FILE)
    if raw:
      m_old = re.search(r"(\d{8,12}:[A-Za-z0-9_-]{30,50})", raw)
      if m_old:
        _set_knowledge_value("TG_BOT_TOKEN:", m_old.group(1))
  m = re.search(r"(\d{8,12}:[A-Za-z0-9_-]{30,50})", raw)
  return m.group(1) if m else ""


def _save_tg_token(token: str):
  _set_knowledge_value("TG_BOT_TOKEN:", token.strip())


def _get_owner_id() -> int | None:
  val = _get_knowledge_value("TG_OWNER_ID:")
  if not val and os.path.exists(LEGACY_TG_OWNER_FILE):
    val = _read_first_line(LEGACY_TG_OWNER_FILE)
    if val.isdigit():
      _set_knowledge_value("TG_OWNER_ID:", val)
  return int(val) if val.isdigit() else None


def _save_owner_id(chat_id: int):
  _set_knowledge_value("TG_OWNER_ID:", str(chat_id))
def _build_tg_prompt_rules() -> str:
  has_token = bool(_get_clean_tg_token())
  has_owner = _get_owner_id() is not None

  if has_token and has_owner:
    status_rule = (
        "ТЕКУЩИЙ СТАТУС ТЕЛЕГРАМА: УЖЕ ПОДКЛЮЧЁН И АКТИВЕН.\n"
        "1. Если пользователь спрашивает, как подключить или настроить Телеграм:\n"
        "   Ответь коротко: «Телеграм уже подключён и работает, можешь сразу писать боту или просить меня отправить туда сообщение или скриншот.»"
    )
  elif has_token:
    status_rule = (
        "ТЕКУЩИЙ СТАТУС ТЕЛЕГРАМА: ТОКЕН СОХРАНЁН, НО АККАУНТ НЕ ПРИВЯЗАН.\n"
        "1. Если пользователь спрашивает, как подключить или настроить Телеграм:\n"
        "   Ответь коротко: «Токен уже сохранён — просто открой своего бота в Телеграме и нажми Старт, чтобы я тебя привязала.»"
    )
  else:
    status_rule = (
        "ТЕКУЩИЙ СТАТУС ТЕЛЕГРАМА: НЕ ПОДКЛЮЧЁН.\n"
        "1. Если пользователь спрашивает, как подключить или настроить Телеграм:\n"
        "   Ответь строго: «Открыла БотФазер, создай бота и скопируй токен.» и добавь тег [TG_OPEN_BOTFATHER]"
    )

  return f"""{PROMPT_BLOCK_START}
УПРАВЛЕНИЕ ТЕЛЕГРАМ-МОСТОМ:
{status_rule}
2. Если пользователь прямо просит СОХРАНИТЬ уже скопированный токен (например: «сохрани токен телеграма», «я скопировал токен»):
   Ответь «Проверяю буфер.» и добавь тег: [TG_SAVE_TOKEN]
3. Если пользователь просит отправить сообщение или заметку в Телеграм (например: «отправь в телеграм ...», «напиши мне в тг ...»):
   Ответь коротко и добавь тег: [TG_SEND: текст сообщения]
4. Если пользователь просит отправить скриншот экрана в Телеграм (например: «скинь скриншот в телеграм», «отправь фото экрана в тг»):
   Ответь коротко и добавь тег: [TG_SCREENSHOT]
5. ИСТОЧНИК СООБЩЕНИЯ (ОПРЕДЕЛЯЙ ТОЛЬКО ПО ПОСЛЕДНЕМУ СООБЩЕНИЮ, НЕ СМОТРИ НА ПРОШЛЫЕ В ИСТОРИИ):
   - Если текущее сообщение начинается с {TG_PREFIX} — пользователь пишет из чата Телеграма (не уточняй с телефона или с ПК, просто говори «из Телеграма»). Отвечай прямо в этот чат (тег [TG_SEND] добавлять НЕ нужно). Если просит озвучить на компьютере, добавь: [TG_SPEAK_PC: текст на русском].
   - Если текущее сообщение начинается с {PC_PREFIX} (или не имеет пометки Телеграма) — пользователь говорит с тобой напрямую с компьютера (голосом или через окно программы). Никогда не говори, что он сейчас пишет из Телеграма.
{PROMPT_BLOCK_END}"""


def _sync_prompt_rules_now():
  if not os.path.exists(PROMPT_FILE):
    return
  try:
    rules_block = _build_tg_prompt_rules()
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()
    pattern = re.compile(
        re.escape(PROMPT_BLOCK_START) + r".*?" + re.escape(PROMPT_BLOCK_END),
        re.DOTALL,
    )
    if pattern.search(content):
      updated = pattern.sub(rules_block, content)
    else:
      updated = content.rstrip() + "\n\n" + rules_block + "\n"
    if updated != content:
      with open(PROMPT_FILE, "w", encoding="utf-8") as f:
        f.write(updated)
  except Exception:
    pass


_sync_prompt_rules_now()


def _ensure_prompt_rules():
  for _ in range(30):
    if os.path.exists(PROMPT_FILE):
      _sync_prompt_rules_now()
      return
    time.sleep(2.0)


def _read_clipboard_tg_token() -> str:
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

  match = re.search(r"\b(\d{8,12}:[A-Za-z0-9_-]{30,50})\b", text.strip())
  return match.group(1) if match else ""


def _get_proxy() -> str | None:
  if os.environ.get("EVA_PROXY_DISABLED") == "1":
    return None

  candidates = [
      os.environ.get("EVA_ACTIVE_PROXY", ""),
      _get_knowledge_value("ACTIVE_PROXY:"),
  ]
  main_mod = sys.modules.get("__main__")
  if main_mod:
    proxy_list = getattr(main_mod, "PROXY_LIST", None)
    if isinstance(proxy_list, list) and proxy_list:
      candidates.append(str(proxy_list[0]))

  for candidate in candidates:
    c = candidate.strip()
    if c.startswith(("socks5://", "socks5h://", "http://", "https://")):
      return c
  return None


def _clean_tags(text: str) -> str:
  return re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", text).strip()


def _build_system_prompt() -> str:
  parts = ["Ты голосовой помощник Ева. Отвечай кратко, живо и по делу."]
  if os.path.exists(PROMPT_FILE):
    try:
      with open(PROMPT_FILE, "r", encoding="utf-8") as f:
        parts = [f.read().strip()]
    except Exception:
      pass

  for extra_path, title in (
      (KNOWLEDGE_FILE, "ДОЛГОВРЕМЕННАЯ ПАМЯТЬ О ПОЛЬЗОВАТЕЛЕ"),
      (LEARNED_FILE, "ИЗУЧЕННЫЕ НАВЫКИ И ПРАВИЛА"),
  ):
    if os.path.exists(extra_path):
      try:
        with open(extra_path, "r", encoding="utf-8") as f:
          txt = f.read().strip()
        if txt:
          parts.append(f"\n=== {title} ===\n{txt}")
      except Exception:
        pass
  return "\n".join(parts)
def _ask_openrouter_direct(user_text: str, proxy_url: str | None) -> str:
  api_key = _read_first_line(API_KEY_FILE)
  if not api_key:
    return "Не найден ключ нейросети."

  sys_prompt = _build_system_prompt()
  url = "https://openrouter.ai" + "/api/v1/chat/completions"
  headers = {
      "Authorization": f"Bearer {api_key}",
      "Content-Type": "application/json",
  }

  for model_id in (
      "tencent/hy4-flash",
      "deepseek/deepseek-v4.1-flash",
      "z-ai/glm-5.3-flash",
  ):
    try:
      payload = {
          "model": model_id,
          "messages": [
              {"role": "system", "content": sys_prompt},
              {
                  "role": "user",
                  "content": (
                      f"{user_text}\n(Отвечай строго по правилам из системного"
                      " промпта и обязательно добавляй системные теги действий"
                      " в квадратных скобках, как при голосовом общении)."
                  ),
              },
          ],
      }
      with httpx.Client(
          proxy=proxy_url, timeout=25.0, trust_env=False
      ) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code == 200:
          data = resp.json()
          choices = data.get("choices") or []
          if choices:
            return choices[0]["message"]["content"].strip()
    except Exception as e:
      print(f"[Телеграм] Сбой модели {model_id}: {e}")
      continue

  return "Не удалось получить ответ от нейросети."


def _execute_ai_tags(raw_answer: str):
  main_mod = sys.modules.get("__main__")
  executors = getattr(main_mod, "EXECUTORS", []) if main_mod else []
  if not executors:
    return

  modules = executors.values() if isinstance(executors, dict) else executors

  for match in re.finditer(
      r"\[([A-Z0-9_]+)(?::\s*([^\]]+))?\]", raw_answer
  ):
    tag_name = match.group(1).strip()
    tag_arg = (match.group(2) or "").strip()
    for mod in modules:
      if hasattr(mod, "execute_tag"):
        try:
          res = mod.execute_tag(tag_name, tag_arg)
          if res:
            break
        except Exception as e:
          print(f"[Телеграм] Ошибка выполнения тега {tag_name}: {e}")


def _send_tg_message(
    token: str, chat_id: int, text: str, proxy_url: str | None
) -> bool:
  tg_base = "https://api." + "telegram.org/bot"
  url = f"{tg_base}{token}/sendMessage"
  clean = _clean_tags(text) or "Готово!"
  try:
    with httpx.Client(proxy=proxy_url, timeout=15.0, trust_env=False) as client:
      r = client.post(url, json={"chat_id": chat_id, "text": clean})
      if r.status_code == 200:
        return True
      print(f"[Телеграм] Ошибка отправки {r.status_code}: {r.text[:100]}")
  except Exception as e:
    print(f"[Телеграм] Сбой отправки: {e}")
  return False


def _send_tg_screenshot(
    token: str, chat_id: int, proxy_url: str | None
) -> bool:
  try:
    from PIL import ImageGrab

    img = ImageGrab.grab()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    tg_base = "https://api." + "telegram.org/bot"
    url = f"{tg_base}{token}/sendPhoto"
    with httpx.Client(proxy=proxy_url, timeout=20.0, trust_env=False) as client:
      r = client.post(
          url,
          data={"chat_id": chat_id, "caption": "Скриншот экрана ПК"},
          files={"photo": ("screen.png", buf, "image/png")},
      )
      return r.status_code == 200
  except Exception as e:
    _send_tg_message(
        token, chat_id, f"Не удалось сделать скриншот: {e}", proxy_url
    )
    return False


def _speak_on_pc(text: str):
  safe_text = (
      text.replace("—", "-")
      .replace("–", "-")
      .replace("\n", " ")
      .replace("\r", " ")
  )
  safe_text = re.sub(r"[^а-яА-ЯёЁ0-9\s.,!?;:\-()]", "", safe_text)
  safe_text = re.sub(r"\s+", " ", safe_text).strip()

  if not safe_text:
    return

  speak_fn = getattr(sys, "_eva_speak_sync", None)
  if not speak_fn:
    main_mod = sys.modules.get("__main__")
    speak_fn = getattr(main_mod, "speak_sync", None) if main_mod else None

  if speak_fn:
    try:
      speak_fn(safe_text)
    except Exception as e:
      print(f"[Телеграм] Ошибка озвучки: {e}")


def _log_to_pc_chat(prefix: str, text: str):
  clean = _clean_tags(text).strip()
  if not clean:
    return
  try:
    print(f"{prefix}: {clean}", flush=True)
  except Exception:
    pass


def _install_pc_source_marker():
  for _ in range(30):
    orig_ask = getattr(sys, "_eva_ask_ai", None)
    if orig_ask and not getattr(orig_ask, "_eva_pc_marked", False):
      async def _wrapped_ask(prompt_text: str, *args, **kwargs):
        txt = str(prompt_text or "").strip()
        if txt and not txt.startswith((TG_PREFIX, PC_PREFIX, "[СООБЩЕНИЕ ИЗ TELEGRAM")):
          prompt_text = f"{PC_PREFIX} {txt}"
        return await orig_ask(prompt_text, *args, **kwargs)

      _wrapped_ask._eva_pc_marked = True
      sys._eva_ask_ai = _wrapped_ask
      return
    time.sleep(0.5)
def _process_incoming_message(
    token: str, chat_id: int, text: str, proxy_url: str | None
):
  clean_user_text = text.strip()
  if not clean_user_text:
    return

  _log_to_pc_chat("Вы (Телеграм)", clean_user_text)
  tg_context_prompt = f"{TG_PREFIX} {clean_user_text}"

  ask_fn = getattr(sys, "_eva_ask_ai", None)
  main_loop = getattr(sys, "_eva_main_loop", None)

  try:
    if ask_fn and main_loop:
      future = asyncio.run_coroutine_threadsafe(
          ask_fn(tg_context_prompt), main_loop
      )
      raw_answer = future.result(timeout=45.0)
    else:
      raw_answer = _ask_openrouter_direct(tg_context_prompt, proxy_url)
      _execute_ai_tags(raw_answer)

    clean_answer = _clean_tags(raw_answer)
    _log_to_pc_chat("Ева (Телеграм)", clean_answer)
    _send_tg_message(token, chat_id, clean_answer, proxy_url)
  except Exception as e:
    print(f"[Телеграм] Ошибка выполнения команды: {e}")
    err_msg = "Не удалось выполнить команду, попробуйте ещё раз."
    _log_to_pc_chat("Ева (Телеграм)", err_msg)
    _send_tg_message(token, chat_id, err_msg, proxy_url)


def _tg_polling_worker(initial_delay: float = 4.0):
  global _BRIDGE_RUNNING
  if _BRIDGE_RUNNING:
    return
  _BRIDGE_RUNNING = True

  if initial_delay > 0:
    time.sleep(initial_delay)

  token = _get_clean_tg_token()
  if not token:
    _BRIDGE_RUNNING = False
    print("[Телеграм] Токен бота не задан.")
    return

  _sync_prompt_rules_now()
  print("[Телеграм] Бот запущен и слушает сообщения!")
  offset = 0
  tg_base = "https://api." + "telegram.org/bot"

  while _BRIDGE_RUNNING:
    current_token = _get_clean_tg_token() or token
    proxy_url = _get_proxy()
    url = f"{tg_base}{current_token}/getUpdates"
    try:
      with httpx.Client(
          proxy=proxy_url, timeout=35.0, trust_env=False
      ) as client:
        resp = client.get(url, params={"offset": offset, "timeout": 25})
        if resp.status_code != 200:
          print(f"[Телеграм] Ошибка опроса {resp.status_code}: {resp.text[:80]}")
          time.sleep(4)
          continue

        data = resp.json()
        for item in data.get("result", []):
          offset = item["update_id"] + 1
          msg = item.get("message") or {}
          chat_id = msg.get("chat", {}).get("id")
          text = (msg.get("text") or "").strip()

          if not chat_id or not text:
            continue

          owner_id = _get_owner_id()
          if owner_id is None:
            _save_owner_id(chat_id)
            _sync_prompt_rules_now()
            owner_id = chat_id
            print(f"[Телеграм] Владелец привязан: {owner_id}")
          elif chat_id != owner_id:
            continue

          if text == "/start":
            _send_tg_message(
                current_token,
                chat_id,
                "Привет! Я Ева. Пиши любые команды — я отвечу здесь и"
                " выполню на ПК.",
                proxy_url,
            )
            continue

          _process_incoming_message(current_token, chat_id, text, proxy_url)

    except Exception as e:
      print(f"[Телеграм] Переподключение ({e})...")
      time.sleep(4)


_CLIPBOARD_WATCH_ACTIVE = False


def _watch_clipboard_for_token(timeout_sec: float = 180.0):
  global _CLIPBOARD_WATCH_ACTIVE
  if _CLIPBOARD_WATCH_ACTIVE:
    return
  _CLIPBOARD_WATCH_ACTIVE = True
  try:
    initial_clip = _read_clipboard_tg_token()
    current_saved = _get_clean_tg_token()
    deadline = time.time() + timeout_sec

    while time.time() < deadline:
      found = _read_clipboard_tg_token()
      if found and found != current_saved and found != initial_clip:
        _save_tg_token(found)
        _set_knowledge_value("TG_OWNER_ID:", "")
        _sync_prompt_rules_now()
        if not _BRIDGE_RUNNING:
          threading.Thread(
              target=_tg_polling_worker, args=(0.3,), daemon=True
          ).start()
        _speak_status(
            "Токен сохранён! Теперь открой своего бота в Телеграме и нажми"
            " Старт."
        )
        return
      time.sleep(0.8)
  finally:
    _CLIPBOARD_WATCH_ACTIVE = False


def execute_tag(tag_name: str, arg: str = "") -> bool:
  if tag_name == "TG_OPEN_BOTFATHER":
    try:
      webbrowser.open("https://t." + "me/BotFather")
    except Exception:
      pass
    threading.Thread(
        target=_watch_clipboard_for_token, args=(180.0,), daemon=True
    ).start()
    return True

  if tag_name == "TG_SAVE_TOKEN":
    new_token = _read_clipboard_tg_token()
    if new_token:
      _save_tg_token(new_token)
      _set_knowledge_value("TG_OWNER_ID:", "")
      _sync_prompt_rules_now()
      if not _BRIDGE_RUNNING:
        threading.Thread(
            target=_tg_polling_worker, args=(0.3,), daemon=True
        ).start()
      threading.Thread(
          target=_speak_status,
          args=(
              "Токен сохранён! Теперь открой своего бота в Телеграме и нажми"
              " Старт.",
          ),
          daemon=True,
      ).start()
    else:
      threading.Thread(
          target=_speak_status,
          args=(
              "В буфере обмена пока нет токена. Скопируй его у БотФазер — я"
              " подхвачу сама.",
          ),
          daemon=True,
      ).start()
    return True

  if tag_name == "TG_SPEAK_PC":
    phrase = arg.strip()
    if phrase:
      threading.Thread(
          target=_speak_on_pc, args=(phrase,), daemon=True
      ).start()
    return True

  if tag_name == "TG_SEND":
    token = _get_clean_tg_token()
    owner_id = _get_owner_id()
    msg_text = arg.strip()
    if token and owner_id and msg_text:
      threading.Thread(
          target=_send_tg_message,
          args=(token, owner_id, msg_text, _get_proxy()),
          daemon=True,
      ).start()
    elif not token or not owner_id:
      threading.Thread(
          target=_speak_status,
          args=(
              "Телеграм ещё не подключён. Сначала сохраните токен бота и"
              " нажмите Старт в чате с ним.",
          ),
          daemon=True,
      ).start()
    return True

  if tag_name == "TG_SCREENSHOT":
    token = _get_clean_tg_token()
    owner_id = _get_owner_id()
    if token and owner_id:
      threading.Thread(
          target=_send_tg_screenshot,
          args=(token, owner_id, _get_proxy()),
          daemon=True,
      ).start()
    else:
      threading.Thread(
          target=_speak_status,
          args=(
              "Телеграм ещё не подключён. Сначала сохраните токен бота и"
              " нажмите Старт в чате с ним.",
          ),
          daemon=True,
      ).start()
    return True

  return False


if not getattr(sys, "_eva_tg_started", False):
  sys._eva_tg_started = True
  threading.Thread(target=_install_pc_source_marker, daemon=True).start()
  threading.Thread(target=_ensure_prompt_rules, daemon=True).start()
  threading.Thread(target=_tg_polling_worker, args=(4.0,), daemon=True).start()
