import json
import os
import re
import sys
import threading
import time

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "БЫСТРЫЙ РЕЖИМ ДИАЛОГА",
    [
        "• Быстрый режим / Турбо режим — мгновенные ответы и живая озвучка",
        "• Обычный режим / Выключи турбо — вернуть стандартную скорость",
    ],
)

_LOCK = threading.Lock()


def _read_brain() -> dict:
  if not os.path.exists(BRAIN_FILE):
    return {}
  try:
    with open(BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
      return data if isinstance(data, dict) else {}
  except Exception:
    return {}


def _write_brain(data: dict):
  try:
    with open(BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
  except Exception:
    pass


def is_turbo_enabled() -> bool:
  with _LOCK:
    data = _read_brain()
    settings = data.get("settings")
    if isinstance(settings, dict) and "EVA_TURBO_MODE" in settings:
      return str(settings["EVA_TURBO_MODE"]).strip().lower() in (
          "1",
          "true",
          "yes",
          "on",
      )
    return True


def set_turbo_enabled(enabled: bool):
  with _LOCK:
    data = _read_brain()
    if not isinstance(data.get("settings"), dict):
      data["settings"] = {}
    data["settings"]["EVA_TURBO_MODE"] = "1" if enabled else "0"
    _write_brain(data)


def _patch_speech_recognition():
  try:
    import speech_recognition as sr

    orig_init = sr.Recognizer.__init__

    def fast_init(self, *args, **kwargs):
      orig_init(self, *args, **kwargs)
      if is_turbo_enabled():
        self.pause_threshold = 0.45
        self.non_speaking_duration = 0.25
        self.phrase_threshold = 0.15

    sr.Recognizer.__init__ = fast_init
  except Exception:
    pass


def _patch_openai_client():
  try:
    from openai.resources.chat import completions

    orig_create = completions.Completions.create

    def fast_create(self, *args, **kwargs):
      if is_turbo_enabled():
        extra = kwargs.get("extra_body")
        if not isinstance(extra, dict):
          extra = {}
        else:
          extra = dict(extra)
        if "reasoning" not in extra:
          extra["reasoning"] = {"effort": "none", "exclude": True}
        kwargs["extra_body"] = extra
        if "max_tokens" not in kwargs or kwargs["max_tokens"] is None:
          kwargs["max_tokens"] = 420
      return orig_create(self, *args, **kwargs)

    completions.Completions.create = fast_create
  except Exception:
    pass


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

    if "TURBO_VOICE_V2_S3PRO" in content:
      return

    cleaned = re.sub(
        r"\n*БЫСТРЫЙ ГОЛОСОВОЙ РЕЖИМ:.*?(?=\n[А-ЯЁA-Z_]{4,}|\Z)",
        "",
        content,
        flags=re.DOTALL,
    )
    cleaned = re.sub(
        r"\n*СТИЛЬ ГОЛОСОВОГО ОТВЕТА:.*?(?=\n[А-ЯЁA-Z_]{4,}|\Z)",
        "",
        cleaned,
        flags=re.DOTALL,
    ).rstrip()

    rules_block = (
        "\n\nБЫСТРЫЙ ГОЛОСОВОЙ РЕЖИМ: <!-- TURBO_VOICE_V2_S3PRO -->\n"
        "- При просьбе включить быстрый или турбо режим выведи [TURBO_ON].\n"
        "- При просьбе выключить быстрый режим выведи [TURBO_OFF].\n\n"
        "СТИЛЬ ГОЛОСОВОГО ОТВЕТА (РАЗМЕТКА FISH AUDIO S3-PRO):\n"
        "- Отвечай живо, естественно и по делу (1–3 коротких предложения).\n"
        "- Ставь теги эмоций строго в квадратных скобках [ ] перед фразой"
        " (никаких круглых скобок): [happy], [sad], [angry], [excited],"
        " [calm], [nervous], [confident], [surprised], [sarcastic],"
        " [frustrated], [scared], [curious], [disdainful], [normal].\n"
        "- Используй теги подачи и пауз: [whispering], [shouting],"
        " [low voice], [emphasis] (перед ударным словом), [short pause],"
        " [long pause].\n"
        "- Для звуков обязательно добавляй текстовое подкрепление после тега:"
        " [laughing] Ха-ха!, [chuckling] Хе-хе, [sighing] Ох..., [gasp] Ах!,"
        " [clear throat] Кхм.\n"
        "- Не перегружай текст: ставь не больше 1–2 тегов на предложение.\n"
        "- ВСЕ числа, даты и аббревиатуры записывай словами с учётом падежей"
        " (например: сто двадцать рублей, двести тысяч, дэ-пэ-эс).\n"
        "- Если вопрос просит выполнить системное действие, выводи ТОЛЬКО"
        " системный тег в верхнем регистре без эмо-тегов и лишних слов.\n"
    )

    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(cleaned + rules_block)
  except Exception:
    pass


def _init_all():
  _patch_speech_recognition()
  _patch_openai_client()
  threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


_init_all()


def on_ready(core_api=None):
  _init_all()


def execute_tag(tag_name: str, arg: str = "") -> str:
  tag = tag_name.strip().upper()
  if tag == "TURBO_ON":
    set_turbo_enabled(True)
    return "[happy] Быстрый голосовой режим включён."
  if tag == "TURBO_OFF":
    set_turbo_enabled(False)
    return "[calm] Вернула обычный режим работы."
  return ""
