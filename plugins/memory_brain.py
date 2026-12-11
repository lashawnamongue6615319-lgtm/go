import builtins
import io
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
import httpx
from openai import OpenAI

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
LEARNED_FILE = os.path.join(BASE_DIR, "learned_skills.txt")
KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.txt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
KEY_FILE = os.path.join(BASE_DIR, "API_KEY.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
API_URL = "https://openrouter.ai" + "/api/v1"

_BRAIN_LOCK = threading.RLock()
_ORIG_OPEN = builtins.open
_ORIG_EXISTS = os.path.exists
_ORIG_ISFILE = os.path.isfile

SKILL_HELP = (
    "ПАМЯТЬ И НАСТРОЙКИ",
    [
        "• «Запомни, что...» или «Запиши правило...» — сохранить в brain.json",
        "• «Меня зовут...» / «Тебя теперь зовут...» — сохранить имена в settings",
        "• «Забудь про...» или «Удали правило...» — удалить из памяти",
    ],
)

PROMPT_BLOCK_START = "# === MEMORY_BRAIN_RULES ==="
PROMPT_BLOCK_END = "# === END_MEMORY_BRAIN_RULES ==="

MEMORY_PROMPT_RULES = f"""{PROMPT_BLOCK_START}
ЕДИНАЯ ДОЛГОВРЕМЕННАЯ ПАМЯТЬ И НАСТРОЙКИ (КРИТИЧЕСКИ ВАЖНО):
1. ИМЕНА И НАСТРОЙКИ В SETTINGS (БЕЗ ДУБЛИРОВАНИЯ В ПАМЯТЬ):
   - Если пользователь называет СВОЁ имя («меня зовут...», «моё имя...», «я Данил») — выведи ТОЛЬКО тег [SET_SETTING: USER_NAME=Имя] (тег [REMEMBER] для имени НЕ выводи!). НИКОГДА не меняй своё собственное имя из-за имени пользователя!
   - Если пользователь просит сменить ИМЯ АССИСТЕНТА («тебя теперь зовут...», «смени своё имя на...», «буду называть тебя...») — выведи ТОЛЬКО тег [SET_SETTING: ASSISTANT_NAME=НовоеИмя].
   - Для сохранения любых других параметров и ключей настроек используй тег [SET_SETTING: КЛЮЧ=ЗНАЧЕНИЕ].
2. ЗАПОМНИТЬ ЛЮБОЙ ФАКТ ИЛИ ПРАВИЛО: Если пользователь просит запомнить личную информацию, предпочтение, факт или правило поведения/команду («запомни...», «запиши...», «научись...», «когда я говорю X, делай Y», «сделай и запомни») — ОБЯЗАТЕЛЬНО выведи тег [REMEMBER: краткий факт или чёткое правило с нужными тегами действий] и коротко подтверди по-русски. Никогда не говори «запомнила» без этого тега!
3. ЗАБЫТЬ ФАКТ ИЛИ ПРАВИЛО: Если пользователь просит забыть или удалить что-то из памяти или правил («забудь...», «удали из памяти...», «удали правило...») — ОБЯЗАТЕЛЬНО выведи тег [FORGET: ключевое слово] и коротко подтверди.
{PROMPT_BLOCK_END}"""

STOP_WORDS = {
    "что", "как", "где", "когда", "про", "об", "обо", "о", "в", "во",
    "на", "с", "со", "к", "ко", "по", "за", "из", "у", "от", "до",
    "для", "и", "а", "но", "или", "же", "бы", "ли", "не", "ни",
    "это", "то", "все", "всё", "мой", "моя", "мое", "моё", "мои",
    "мою", "моем", "моём", "меня", "мне", "мной", "тебя", "тебе",
    "пользователь", "пользователя", "пользователю", "пользователем",
    "ева", "еву", "еве", "евой", "забудь", "удали", "сотри", "правило", "факт",
}

_SETTING_RE = re.compile(r"^([A-Z0-9_а-яА-ЯёЁ-]+)\s*[:=]\s*(.*)$")


def _norm_path(p):
  if not isinstance(p, (str, bytes, os.PathLike)):
    return ""
  try:
    return os.path.normcase(os.path.abspath(os.fspath(p)))
  except Exception:
    return ""


_NORM_KNOWLEDGE = _norm_path(KNOWLEDGE_FILE)
_NORM_LEARNED = _norm_path(LEARNED_FILE)


def _default_settings():
  wake_env = os.environ.get("EVA_ASSISTANT_NAME", "").strip()
  return {
      "ASSISTANT_NAME": wake_env or "Ева",
      "USER_NAME": "",
  }


def _load_brain():
  with _BRAIN_LOCK:
    defaults = _default_settings()
    if _ORIG_EXISTS(BRAIN_FILE):
      try:
        with _ORIG_OPEN(BRAIN_FILE, "r", encoding="utf-8") as f:
          data = json.load(f)
        if isinstance(data, dict):
          if not isinstance(data.get("memory"), list):
            data["memory"] = []
          if not isinstance(data.get("settings"), dict):
            data["settings"] = {}
          for k, v in defaults.items():
            data["settings"].setdefault(k, v)
          return data
      except Exception:
        pass
    return {"memory": [], "settings": defaults}


def _save_brain(data):
  with _BRAIN_LOCK:
    defaults = _default_settings()
    if not isinstance(data.get("settings"), dict):
      data["settings"] = {}
    for k, v in defaults.items():
      data["settings"].setdefault(k, v)
    for idx, item in enumerate(data.get("memory", []), start=1):
      if isinstance(item, dict):
        item["id"] = idx
    with _ORIG_OPEN(BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
def _render_virtual_knowledge(data):
  lines = []
  settings = data.get("settings", {})
  if isinstance(settings, dict):
    for k, v in settings.items():
      if str(v).strip():
        lines.append(f"{k}: {v}")
  memory = data.get("memory", [])
  if isinstance(memory, list):
    if lines and memory:
      lines.append("")
    for item in memory:
      if isinstance(item, dict):
        txt = str(item.get("text", "")).strip()
        if txt:
          lines.append(f"- {txt}")
  return "\n".join(lines) + ("\n" if lines else "")


def _apply_name_side_effects(key, value):
  k = key.strip().upper()
  v = value.strip()
  if k == "ASSISTANT_NAME" and v:
    os.environ["EVA_ASSISTANT_NAME"] = v
    sys._eva_assistant_name = v
    wake_file = os.path.join(BASE_DIR, "WAKE_WORD.txt")
    try:
      with _ORIG_OPEN(wake_file, "w", encoding="utf-8") as f:
        f.write(v)
    except Exception:
      pass
    cb = getattr(sys, "_eva_on_assistant_name_changed", None)
    if callable(cb):
      try:
        cb(v)
      except Exception:
        pass
  elif k == "USER_NAME" and v:
    os.environ["EVA_USER_NAME"] = v
    sys._eva_user_name = v


def _set_setting(key, value):
  k = re.sub(r"[^A-Z0-9_]", "_", key.strip().upper()).strip("_")
  v = str(value).strip()
  if not k:
    return
  with _BRAIN_LOCK:
    data = _load_brain()
    if str(data["settings"].get(k, "")).strip() == v:
      return
    data["settings"][k] = v
    _save_brain(data)
    _apply_name_side_effects(k, v)
    print(f"⚙️ Ева сохранила настройку в brain.json: {k} = {v}")


def _extract_auto_setting_from_fact(text):
  m_user = re.search(
      r"(?:пользователя\s+зовут|имя\s+пользователя)\s*[:\-—]?\s*([А-ЯЁA-Z][а-яёa-z-]+)",
      text,
      re.IGNORECASE,
  )
  if m_user:
    _set_setting("USER_NAME", m_user.group(1).strip().capitalize())
    return True

  m_bot = re.search(
      r"(?:ассистента\s+зовут|имя\s+ассистента|тебя\s+зовут)\s*[:\-—]?\s*([А-ЯЁA-Z][а-яёa-z-]+)",
      text,
      re.IGNORECASE,
  )
  if m_bot:
    _set_setting("ASSISTANT_NAME", m_bot.group(1).strip().capitalize())
    return True

  return False


def _add_memory_entry(raw_text, is_rule=False):
  text = raw_text.strip()
  if not text:
    return
  has_tags = bool(re.search(r"\[[A-Z0-9_]+(?::[^\]]*)?\]", text))
  if is_rule or has_tags:
    text = _compress_rule_with_ai(text)
    kind = "rule"
  else:
    kind = "fact"
    if _extract_auto_setting_from_fact(text):
      return

  with _BRAIN_LOCK:
    data = _load_brain()
    existing_low = {
        str(item.get("text", "")).strip().lower()
        for item in data["memory"]
        if isinstance(item, dict)
    }
    if text.lower() not in existing_low:
      data["memory"].append({
          "id": len(data["memory"]) + 1,
          "type": kind,
          "text": text,
          "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
      })
      _save_brain(data)
      print(f"🧠 Ева сохранила в brain.json ({kind}): {text}")


def _extract_auto_setting_from_fact(text):
  m_user = re.search(
      r"(?:пользователя\s+зовут|имя\s+пользователя)\s*[:\-—]?\s*([А-ЯЁA-Z][а-яёa-z-]+)",
      text,
      re.IGNORECASE,
  )
  if m_user:
    _set_setting("USER_NAME", m_user.group(1).strip().capitalize())

  m_bot = re.search(
      r"(?:ассистента\s+зовут|имя\s+ассистента|тебя\s+зовут)\s*[:\-—]?\s*([А-ЯЁA-Z][а-яёa-z-]+)",
      text,
      re.IGNORECASE,
  )
  if m_bot:
    _set_setting("ASSISTANT_NAME", m_bot.group(1).strip().capitalize())


def _ingest_text_into_brain(text, default_kind="fact", replace_all=False):
  with _BRAIN_LOCK:
    data = _load_brain()
    new_settings = _default_settings() if replace_all else dict(data.get("settings", {}))
    kept_mem = [] if replace_all else list(data.get("memory", []))
    existing_low = {
        str(m.get("text", "")).strip().lower()
        for m in kept_mem
        if isinstance(m, dict)
    }
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for raw in text.splitlines():
      s = raw.strip()
      if not s or s.startswith("#"):
        continue
      if not s.startswith("- "):
        m = _SETTING_RE.match(s)
        if m and m.group(1).isupper():
          k = m.group(1).strip()
          v = m.group(2).strip()
          new_settings[k] = v
          _apply_name_side_effects(k, v)
          continue
      clean = s[2:].strip() if s.startswith("- ") else s
      if clean and clean.lower() not in existing_low:
        kept_mem.append({
            "id": len(kept_mem) + 1,
            "type": default_kind,
            "text": clean,
            "created_at": now_str,
        })
        existing_low.add(clean.lower())

    data["settings"] = new_settings
    data["memory"] = kept_mem
    _save_brain(data)


class _VirtualBrainStream(io.StringIO):

  def __init__(self, initial_text="", mode="r", kind="fact"):
    super().__init__(initial_text)
    self._mode = mode
    self._kind = kind
    if "a" in mode:
      self.seek(0, io.SEEK_END)

  def close(self):
    if not self.closed and any(c in self._mode for c in ("w", "a", "+")):
      content = self.getvalue()
      _ingest_text_into_brain(
          content, default_kind=self._kind, replace_all=("w" in self._mode)
      )
    super().close()


def _patched_open(file, mode="r", *args, **kwargs):
  np = _norm_path(file)
  if np in (_NORM_KNOWLEDGE, _NORM_LEARNED):
    kind = "rule" if np == _NORM_LEARNED else "fact"
    if "r" in mode and "+" not in mode:
      text = _render_virtual_knowledge(_load_brain()) if np == _NORM_KNOWLEDGE else ""
      return _VirtualBrainStream(text, mode=mode, kind=kind)
    initial = ""
    if ("a" in mode or "+" in mode) and np == _NORM_KNOWLEDGE:
      initial = _render_virtual_knowledge(_load_brain())
    return _VirtualBrainStream(initial, mode=mode, kind=kind)
  return _ORIG_OPEN(file, mode, *args, **kwargs)
def _patched_exists(path):
  if _norm_path(path) in (_NORM_KNOWLEDGE, _NORM_LEARNED):
    return True
  return _ORIG_EXISTS(path)


def _patched_isfile(path):
  if _norm_path(path) in (_NORM_KNOWLEDGE, _NORM_LEARNED):
    return True
  return _ORIG_ISFILE(path)


def _migrate_and_remove_legacy_txt():
  with _BRAIN_LOCK:
    data = _load_brain()
    _save_brain(data)
    for k, v in data.get("settings", {}).items():
      _apply_name_side_effects(k, str(v))
    for path, kind in ((KNOWLEDGE_FILE, "fact"), (LEARNED_FILE, "rule")):
      if _ORIG_EXISTS(path):
        try:
          with _ORIG_OPEN(path, "r", encoding="utf-8") as f:
            txt = f.read()
          if txt.strip():
            _ingest_text_into_brain(txt, default_kind=kind, replace_all=False)
          os.remove(path)
        except Exception:
          pass


_migrate_and_remove_legacy_txt()
builtins.open = _patched_open
os.path.exists = _patched_exists
os.path.isfile = _patched_isfile


def _sync_prompt_rules():
  for _ in range(30):
    if _ORIG_EXISTS(PROMPT_FILE):
      try:
        with _ORIG_OPEN(PROMPT_FILE, "r", encoding="utf-8") as f:
          content = f.read()
        pattern = re.compile(
            re.escape(PROMPT_BLOCK_START)
            + r".*?"
            + re.escape(PROMPT_BLOCK_END),
            re.DOTALL,
        )
        if pattern.search(content):
          new_content = pattern.sub(MEMORY_PROMPT_RULES, content)
        else:
          new_content = content.rstrip() + "\n\n" + MEMORY_PROMPT_RULES + "\n"
        if new_content != content:
          with _ORIG_OPEN(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(new_content)
        return
      except Exception:
        pass
    time.sleep(2)


threading.Thread(target=_sync_prompt_rules, daemon=True).start()


def _get_proxy():
  if "EVA_ACTIVE_PROXY" in os.environ:
    return os.environ["EVA_ACTIVE_PROXY"] or None
  if _ORIG_EXISTS(PROXY_FILE):
    with _ORIG_OPEN(PROXY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        val = line.strip()
        if val and not val.startswith("#"):
          return None if val.lower() == "direct" else val
  return None


def _get_stems(text):
  words = re.findall(r"[а-яёa-z0-9]{2,}", text.lower())
  stems = set()
  for w in words:
    if w in STOP_WORDS:
      continue
    if len(w) >= 7:
      stems.add(w[:-2])
    elif len(w) >= 5:
      stems.add(w[:-1])
    else:
      stems.add(w)
  return stems


def _compress_rule_with_ai(raw_instruction):
  if not _ORIG_EXISTS(KEY_FILE):
    return raw_instruction
  with _ORIG_OPEN(KEY_FILE, "r", encoding="utf-8") as f:
    key = f.read().strip()
  if not key:
    return raw_instruction

  client = OpenAI(
      api_key=key,
      base_url=API_URL,
      timeout=15.0,
      max_retries=1,
      http_client=httpx.Client(proxy=_get_proxy(), timeout=15.0),
  )
  try:
    resp = client.chat.completions.create(
        model="tencent/hy4-flash",
        messages=(
            {
                "role": "system",
                "content": (
                    "Ты модуль структурирования памяти голосового помощника Евы."
                    " Пользователь обучает Еву новому правилу, связке команд"
                    " (макросу) или особенности работы с ПК."
                    " Сформулируй это в ОДНУ чёткую строчку-инструкцию для"
                    " самой Евы (от второго лица: 'Когда пользователь"
                    " говорит..., делай...'). Если в правиле указаны команды"
                    " или теги в квадратных скобках (например [KEY_PRESS: ...],"
                    " [DICTATION_ONCE: ...]), ОБЯЗАТЕЛЬНО сохрани их в"
                    " точности! Верни ТОЛЬКО одну готовую строчку без пояснений."
                ),
            },
            {"role": "user", "content": raw_instruction},
        ),
        temperature=0.1,
        max_tokens=160,
    )
    first = next(iter(resp.choices), None)
    if first and first.message and first.message.content:
      return first.message.content.strip()
  except Exception as e:
    print(f"[Ошибка мозга обучения]: {e}")
  finally:
    client.close()
  return raw_instruction


def _add_memory_entry(raw_text, is_rule=False):
  text = raw_text.strip()
  if not text:
    return
  has_tags = bool(re.search(r"\[[A-Z0-9_]+(?::[^\]]*)?\]", text))
  if is_rule or has_tags:
    text = _compress_rule_with_ai(text)
    kind = "rule"
  else:
    kind = "fact"
    _extract_auto_setting_from_fact(text)

  with _BRAIN_LOCK:
    data = _load_brain()
    existing_low = {
        str(item.get("text", "")).strip().lower()
        for item in data["memory"]
        if isinstance(item, dict)
    }
    if text.lower() not in existing_low:
      data["memory"].append({
          "id": len(data["memory"]) + 1,
          "type": kind,
          "text": text,
          "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
      })
      _save_brain(data)
      print(f"🧠 Ева сохранила в brain.json ({kind}): {text}")


def _remove_memory_entry(query):
  kw = query.strip()
  if not kw:
    return 0
  query_stems = _get_stems(kw) or {kw.lower()}

  with _BRAIN_LOCK:
    data = _load_brain()
    items = data.get("memory", [])
    if not items:
      return 0

    scored = []
    max_score = 0
    for item in items:
      line_low = str(item.get("text", "")).lower()
      score = sum(
          1 for st in query_stems if re.search(r"\b" + re.escape(st), line_low)
      )
      scored.append((item, score))
      if score > max_score:
        max_score = score

    if max_score == 0:
      return 0

    kept = [item for item, score in scored if score < max_score]
    removed = len(items) - len(kept)
    if removed > 0:
      data["memory"] = kept
      _save_brain(data)
    return removed


def execute_tag(tag_name, arg=""):
  """Исполняет теги единой памяти [REMEMBER], [TRAIN], [FORGET], [UNTRAIN], [SET_SETTING]."""
  if tag_name in ("SET_SETTING", "SETTING"):
    if "=" in arg:
      k, v = arg.split("=", 1)
      _set_setting(k, v)
    elif ":" in arg:
      k, v = arg.split(":", 1)
      _set_setting(k, v)
    return True

  if tag_name in ("REMEMBER", "TRAIN"):
    _add_memory_entry(arg, is_rule=(tag_name == "TRAIN"))
    return True

  if tag_name in ("FORGET", "UNTRAIN"):
    removed = _remove_memory_entry(arg)
    print(f"🧠 Ева обновила brain.json: удалено записей ({removed})")
    return True

  return False
