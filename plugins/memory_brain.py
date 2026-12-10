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

_BRAIN_LOCK = threading.Lock()
_LAST_BRAIN_MTIME = 0.0

SKILL_HELP = (
    "ПАМЯТЬ И САМООБУЧЕНИЕ",
    [
        "• «Запомни, что...» или «Запиши правило...» — сохранить в единую память",
        "• «Забудь про...» или «Удали правило...» — удалить из памяти",
    ],
)

PROMPT_BLOCK_START = "# === MEMORY_BRAIN_RULES ==="
PROMPT_BLOCK_END = "# === END_MEMORY_BRAIN_RULES ==="

MEMORY_PROMPT_RULES = f"""{PROMPT_BLOCK_START}
ЕДИНАЯ ДОЛГОВРЕМЕННАЯ ПАМЯТЬ И ПРАВИЛА (КРИТИЧЕСКИ ВАЖНО):
1. ЗАПОМНИТЬ ЛЮБОЙ ФАКТ ИЛИ ПРАВИЛО: Если пользователь просит запомнить личную информацию, предпочтение, настройку, факт или правило поведения/команду («запомни...», «запиши...», «научись...», «когда я говорю X, делай Y», «сделай и запомни») — ОБЯЗАТЕЛЬНО выведи тег [REMEMBER: краткий факт или чёткое правило с нужными тегами действий] и коротко подтверди по-русски. Никогда не говори «запомнила» без этого тега! Если пользователь просил «сделай и запомни», выведи И теги самого действия, И тег [REMEMBER: ...].
2. ЗАБЫТЬ ФАКТ ИЛИ ПРАВИЛО: Если пользователь просит забыть или удалить что-то из памяти или правил («забудь...», «удали из памяти...», «удали правило...») — ОБЯЗАТЕЛЬНО выведи тег [FORGET: ключевое слово] и коротко подтверди.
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

TECH_PREFIXES = (
    "APP_PATH_",
    "TG_BOT_TOKEN:",
    "TG_OWNER_ID:",
    "EVA_TURBO_MODE",
    "EVA_MIC_OFF",
    "WEB_ENGINE:",
    "SEARCH_ENGINE:",
)


def _is_tech_line(line):
  stripped = line.strip()
  if not stripped or stripped.startswith("#"):
    return True
  return any(stripped.startswith(p) for p in TECH_PREFIXES)


def _load_brain_unlocked():
  if os.path.exists(BRAIN_FILE):
    try:
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
      if isinstance(data, dict) and isinstance(data.get("memory"), list):
        data.setdefault("settings", {})
        return data
    except Exception:
      pass
  return {"memory": [], "settings": {}}


def _sync_mirror_files_unlocked(data):
  global _LAST_BRAIN_MTIME
  tech_lines = []
  if os.path.exists(KNOWLEDGE_FILE):
    try:
      with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
        for raw in f:
          s = raw.strip()
          if s and not s.startswith("- ") and _is_tech_line(s):
            tech_lines.append(s)
    except Exception:
      pass

  memory_lines = [
      f"- {item['text'].strip()}"
      for item in data.get("memory", [])
      if isinstance(item, dict) and item.get("text", "").strip()
  ]

  out_lines = []
  if tech_lines:
    out_lines.extend(tech_lines)
  if memory_lines:
    if out_lines:
      out_lines.append("")
    out_lines.extend(memory_lines)

  new_knowledge = "\n".join(out_lines) + ("\n" if out_lines else "")
  try:
    old_knowledge = ""
    if os.path.exists(KNOWLEDGE_FILE):
      with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
        old_knowledge = f.read()
    if old_knowledge != new_knowledge:
      with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
        f.write(new_knowledge)
  except Exception:
    pass

  if os.path.exists(LEARNED_FILE):
    try:
      with open(LEARNED_FILE, "r", encoding="utf-8") as f:
        old_learned = f.read()
      if old_learned.strip():
        with open(LEARNED_FILE, "w", encoding="utf-8") as f:
          f.write("")
    except Exception:
      pass

  if os.path.exists(BRAIN_FILE):
    try:
      _LAST_BRAIN_MTIME = os.path.getmtime(BRAIN_FILE)
    except Exception:
      pass
def _save_brain_unlocked(data):
  for idx, item in enumerate(data.get("memory", []), start=1):
    item["id"] = idx
  with open(BRAIN_FILE, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
  _sync_mirror_files_unlocked(data)


def _migrate_legacy_files():
  with _BRAIN_LOCK:
    data = _load_brain_unlocked()
    existing_low = {
        item.get("text", "").strip().lower()
        for item in data["memory"]
        if isinstance(item, dict)
    }
    changed = False
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for src_file, kind in ((KNOWLEDGE_FILE, "fact"), (LEARNED_FILE, "rule")):
      if not os.path.exists(src_file):
        continue
      try:
        with open(src_file, "r", encoding="utf-8") as f:
          for raw in f:
            s = raw.strip()
            if not s or _is_tech_line(s):
              continue
            clean = s[2:].strip() if s.startswith("- ") else s
            if clean and clean.lower() not in existing_low:
              data["memory"].append({
                  "id": len(data["memory"]) + 1,
                  "type": kind,
                  "text": clean,
                  "created_at": now_str,
              })
              existing_low.add(clean.lower())
              changed = True
      except Exception:
        pass

    if changed or not os.path.exists(BRAIN_FILE):
      _save_brain_unlocked(data)
    else:
      _sync_mirror_files_unlocked(data)


def _watch_brain_worker():
  global _LAST_BRAIN_MTIME
  while True:
    time.sleep(3)
    try:
      if os.path.exists(BRAIN_FILE):
        mtime = os.path.getmtime(BRAIN_FILE)
        if mtime != _LAST_BRAIN_MTIME:
          with _BRAIN_LOCK:
            data = _load_brain_unlocked()
            _sync_mirror_files_unlocked(data)
    except Exception:
      pass


def _sync_prompt_rules():
  for _ in range(30):
    if os.path.exists(PROMPT_FILE):
      try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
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
          with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(new_content)
        return
      except Exception:
        pass
    time.sleep(2)


_migrate_legacy_files()
threading.Thread(target=_sync_prompt_rules, daemon=True).start()
threading.Thread(target=_watch_brain_worker, daemon=True).start()


def _get_proxy():
  if "EVA_ACTIVE_PROXY" in os.environ:
    return os.environ["EVA_ACTIVE_PROXY"] or None
  if os.path.exists(PROXY_FILE):
    with open(PROXY_FILE, "r", encoding="utf-8") as f:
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
  if not os.path.exists(KEY_FILE):
    return raw_instruction
  with open(KEY_FILE, "r", encoding="utf-8") as f:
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

  with _BRAIN_LOCK:
    data = _load_brain_unlocked()
    existing_low = {
        item.get("text", "").strip().lower()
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
      _save_brain_unlocked(data)
      print(f"🧠 Ева сохранила в brain.json ({kind}): {text}")


def _remove_memory_entry(query):
  kw = query.strip()
  if not kw:
    return 0
  query_stems = _get_stems(kw) or {kw.lower()}

  with _BRAIN_LOCK:
    data = _load_brain_unlocked()
    items = data.get("memory", [])
    if not items:
      return 0

    scored = []
    max_score = 0
    for item in items:
      line_low = item.get("text", "").lower()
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
      _save_brain_unlocked(data)
    return removed


def execute_tag(tag_name, arg=""):
  """Исполняет теги единой памяти [REMEMBER], [TRAIN], [FORGET], [UNTRAIN]."""
  if tag_name in ("REMEMBER", "TRAIN"):
    _add_memory_entry(arg, is_rule=(tag_name == "TRAIN"))
    return True

  if tag_name in ("FORGET", "UNTRAIN"):
    removed = _remove_memory_entry(arg)
    print(f"🧠 Ева обновила brain.json: удалено записей ({removed})")
    return True

  return False
