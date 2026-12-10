import json
import os
import sys
import threading
import time
import httpx
import speech_recognition as sr

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")

SKILL_HELP = (
    "СКОРОСТЬ РЕЧИ И ДИАЛОГА",
    [
        "• Включи турбо-режим — быстрый отклик и короткие ответы",
        "• Выключи турбо-режим — обычный режим развёрнутых ответов",
    ],
)

_patched_flag = False
_turbo_enabled = True


def _load_turbo_state() -> bool:
  if not os.path.exists(BRAIN_FILE):
    return True
  try:
    with open(BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
    if isinstance(data, dict):
      settings = data.get("settings", {})
      if isinstance(settings, dict) and "EVA_TURBO_MODE" in settings:
        return str(settings["EVA_TURBO_MODE"]).strip() != "0"
  except Exception:
    pass
  return True


def _save_turbo_state(enabled: bool):
  try:
    data = {}
    if os.path.exists(BRAIN_FILE):
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        loaded = json.load(f)
        if isinstance(loaded, dict):
          data = loaded
    settings = data.setdefault("settings", {})
    if isinstance(settings, dict):
      settings["EVA_TURBO_MODE"] = "1" if enabled else "0"
    with open(BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
  except Exception:
    pass


_turbo_enabled = _load_turbo_state()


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

    if "FAST_PIPELINE_V4" in content:
      return

    cleaned = [
        line
        for line in content.splitlines()
        if "FAST_PIPELINE_" not in line
        and "[TURBO_ON]" not in line
        and "[TURBO_OFF]" not in line
        and "турбо-режим" not in line.lower()
    ]
    base_text = "\n".join(cleaned).rstrip()
    base_text += (
        "\n\nСКОРОСТЬ И ФОРМАТ ОТВЕТА (НИЧЕГО НЕ ПИШИ ОТ СЕБЯ): <!--"
        " FAST_PIPELINE_V4 -->\n- В голосовом диалоге отвечай живо, коротко и"
        " по сути (1–2 предложения).\n- Если пользователь просит ускорить"
        " ответы или включить быстрый режим диалога, выведи СТРОГО ТОЛЬКО"
        " [TURBO_ON] без слов от себя.\n- Если пользователь просит вернуть"
        " обычный режим или отключить быстрый режим, выведи СТРОГО ТОЛЬКО"
        " [TURBO_OFF] без слов от себя."
    )
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + "\n")
  except Exception:
    pass


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def _apply_mic_thresholds():
  main_mod = sys.modules.get("__main__")
  if main_mod:
    for obj in list(vars(main_mod).values()):
      if isinstance(obj, sr.Recognizer):
        if _turbo_enabled:
          obj.pause_threshold = 0.45
          obj.non_speaking_duration = 0.35
          obj.phrase_threshold = 0.20
        else:
          obj.pause_threshold = 0.80
          obj.non_speaking_duration = 0.50
          obj.phrase_threshold = 0.30


def _patch_async_openai():
  try:
    from openai.resources.chat import completions as chat_comp
  except Exception:
    return

  orig_async_create = chat_comp.AsyncCompletions.create

  async def fast_async_create(self, *args, **kwargs):
    if _turbo_enabled:
      extra = dict(kwargs.get("extra_body") or {})
      if "reasoning" not in extra:
        extra["reasoning"] = {"effort": "none"}
      kwargs["extra_body"] = extra

      cur_max = kwargs.get("max_tokens")
      if cur_max is None or cur_max > 280:
        kwargs["max_tokens"] = 280
      kwargs["timeout"] = 6.5
    return await orig_async_create(self, *args, **kwargs)

  chat_comp.AsyncCompletions.create = fast_async_create


def _warmup_connections():
  proxy_url = os.environ.get("EVA_ACTIVE_PROXY", "").strip() or None
  if not proxy_url and os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          s = line.strip()
          if s and not s.startswith("#"):
            proxy_url = None if s.lower() == "direct" else s
            break
    except Exception:
      pass

  for url, px in (
      ("https://openrouter." + "ai/api/v1/models", proxy_url),
      ("https://api." + "fish.audio/", None),
  ):
    try:
      with httpx.Client(proxy=px, timeout=3.0) as cl:
        cl.head(url)
    except Exception:
      pass


def _install_all():
  global _patched_flag
  if _patched_flag:
    return
  _patched_flag = True
  _apply_mic_thresholds()
  _patch_async_openai()
  threading.Thread(target=_warmup_connections, daemon=True).start()


def on_ready(core_api: dict):
  _install_all()


def execute_tag(tag_name: str, arg: str = "") -> bool:
  global _turbo_enabled
  tag = (tag_name or "").strip().upper()
  if tag == "TURBO_ON":
    _turbo_enabled = True
    _save_turbo_state(True)
    _apply_mic_thresholds()
    speak_fn = getattr(sys, "_eva_speak_sync", None)
    if callable(speak_fn):
      speak_fn("Быстрый режим включён.")
    return True
  if tag == "TURBO_OFF":
    _turbo_enabled = False
    _save_turbo_state(False)
    _apply_mic_thresholds()
    speak_fn = getattr(sys, "_eva_speak_sync", None)
    if callable(speak_fn):
      speak_fn("Обычный режим включён.")
    return True
  return False


threading.Thread(
    target=lambda: (time.sleep(0.5), _install_all()), daemon=True
).start()
