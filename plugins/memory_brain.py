import os
import re
import sys
import threading
import time
import httpx
from openai import OpenAI

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LEARNED_FILE = os.path.join(BASE_DIR, "learned_skills.txt")
KNOWLEDGE_FILE = os.path.join(BASE_DIR, "knowledge.txt")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
KEY_FILE = os.path.join(BASE_DIR, "API_KEY.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
API_URL = "https://openrouter.ai" + "/api/v1"

SKILL_HELP = (
    "ПАМЯТЬ И САМООБУЧЕНИЕ",
    [
        "• «Запомни, что...» — сохранить факт в долговременную память",
        "• «Забудь про...» — удалить факт из памяти",
        "• «Запомни правило: когда я говорю X, делай Y» — обучить новому навыку или связке команд",
        "• «Забудь правило про...» — удалить выученное правило",
    ],
)

PROMPT_BLOCK_START = "# === MEMORY_BRAIN_RULES ==="
PROMPT_BLOCK_END = "# === END_MEMORY_BRAIN_RULES ==="

MEMORY_PROMPT_RULES = f"""{PROMPT_BLOCK_START}
ДОЛГОВРЕМЕННАЯ ПАМЯТЬ И САМООБУЧЕНИЕ (КРИТИЧЕСКИ ВАЖНО):
1. ЗАПОМНИТЬ ФАКТ: Если пользователь просит запомнить личную информацию, предпочтение, имя, пароль, настройку или факт («запомни, что...», «запиши в память...») — ОБЯЗАТЕЛЬНО выведи тег [REMEMBER: краткий факт] и коротко подтверди. Никогда не говори «запомнила» без этого тега!
2. ЗАБЫТЬ ФАКТ: Если пользователь просит забыть или удалить факт из памяти («забудь, что...», «удали из памяти...») — ОБЯЗАТЕЛЬНО выведи тег [FORGET: ключевое слово] и подтверди.
3. САМООБУЧЕНИЕ И ПРАВИЛА (МАКРОСЫ): Если пользователь просит запомнить правило поведения, команду или связку действий («запомни правило...», «научись...», «когда я говорю X, делай Y», «сделай и запомни правило») — ОБЯЗАТЕЛЬНО выведи тег [TRAIN: подробное описание правила с указанием нужных тегов действий] и подтверди. Если пользователь просил «сделай и запомни», выведи И теги самого действия, И тег [TRAIN: ...].
4. УДАЛИТЬ ПРАВИЛО: Если пользователь просит забыть правило или навык («забудь правило про...», «удали правило...») — ОБЯЗАТЕЛЬНО выведи тег [UNTRAIN: ключевое слово] и подтверди.
{PROMPT_BLOCK_END}"""

STOP_WORDS = {
    "что", "как", "где", "когда", "про", "об", "обо", "о", "в", "во",
    "на", "с", "со", "к", "ко", "по", "за", "из", "у", "от", "до",
    "для", "и", "а", "но", "или", "же", "бы", "ли", "не", "ни",
    "это", "то", "все", "всё", "мой", "моя", "мое", "моё", "мои",
    "мою", "моем", "моём", "меня", "мне", "мной", "тебя", "тебе",
    "пользователь", "пользователя", "пользователю", "пользователем",
    "ева", "еву", "еве", "евой", "забудь", "удали", "сотри", "правило", "факт"
}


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


threading.Thread(target=_sync_prompt_rules, daemon=True).start()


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


def get_learned_rules():
  if os.path.exists(LEARNED_FILE):
    try:
      with open(LEARNED_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()
    except Exception:
      pass
  return ""


def get_knowledge():
  if os.path.exists(KNOWLEDGE_FILE):
    try:
      with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
        return f.read().strip()
    except Exception:
      pass
  return ""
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


def _smart_remove_lines(file_path, query):
  if not os.path.exists(file_path):
    return 0
  query_stems = _get_stems(query)
  if not query_stems:
    query_stems = {query.strip().lower()}

  with open(file_path, "r", encoding="utf-8") as f:
    lines = f.readlines()

  scored_lines = []
  max_score = 0
  for idx, line in enumerate(lines):
    line_low = line.lower()
    score = sum(
        1 for st in query_stems if re.search(r"\b" + re.escape(st), line_low)
    )
    scored_lines.append((idx, line, score))
    if score > max_score:
      max_score = score

  if max_score == 0:
    return 0

  new_lines = [line for _, line, score in scored_lines if score < max_score]
  removed_count = len(lines) - len(new_lines)

  if removed_count > 0:
    with open(file_path, "w", encoding="utf-8") as f:
      f.writelines(new_lines)

  return removed_count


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


def execute_tag(tag_name, arg=""):
  """Исполняет теги памяти [REMEMBER: факт], [FORGET: слово], [TRAIN: правило], [UNTRAIN: слово]."""
  if tag_name == "REMEMBER":
    fact = arg.strip()
    if not fact:
      return True
    current = get_knowledge()
    if fact.lower() not in current.lower():
      try:
        with open(KNOWLEDGE_FILE, "a", encoding="utf-8") as f:
          f.write(f"- {fact}\n")
        print(f"🧠 Ева обновила память: {fact}")
      except Exception as e:
        print(f"[Ошибка записи памяти]: {e}")
    return True

  if tag_name == "FORGET":
    kw = arg.strip()
    if not kw:
      return True
    try:
      removed = _smart_remove_lines(KNOWLEDGE_FILE, kw)
      print(f"🧠 Ева обновила память: удалено фактов ({removed})")
    except Exception as e:
      print(f"[Ошибка удаления из knowledge.txt]: {e}")
    return True

  if tag_name == "TRAIN":
    raw_rule = arg.strip()
    if not raw_rule:
      return True
    structured_rule = _compress_rule_with_ai(raw_rule)
    current = get_learned_rules()
    if structured_rule.lower() not in current.lower():
      try:
        with open(LEARNED_FILE, "a", encoding="utf-8") as f:
          f.write(f"- {structured_rule}\n")
        print(f"🎓 Ева усвоила правило: {structured_rule}")
      except Exception as e:
        print(f"[Ошибка записи правила]: {e}")
    return True

  if tag_name == "UNTRAIN":
    kw = arg.strip()
    if not kw:
      return True
    try:
      removed = _smart_remove_lines(LEARNED_FILE, kw)
      print(f"🎓 Ева обновила навыки: удалено правил ({removed})")
    except Exception as e:
      print(f"[Ошибка удаления из learned_skills.txt]: {e}")
    return True

  return False
