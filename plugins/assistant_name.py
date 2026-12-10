import ctypes
import json
import os
import re
import sys
import threading

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
DEFAULT_NAME = "Ева"
DEFAULT_WAKES = ("ева", "еву", "еве", "евой", "eva")
_CURRENT_NAME = DEFAULT_NAME
_HOOKS_INSTALLED = False

SKILL_HELP = (
    "СМЕНА ИМЕНИ ПОМОЩНИКА",
    [
        "• «Теперь тебя зовут Алиса» — сменить имя и слово активации",
        "• «Верни прежнее имя» — сбросить имя обратно на Еву",
    ],
)

PROMPT_RULE = (
    "\n### СМЕНА ИМЕНИ АССИСТЕНТА (assistant_name):\n"
    "- Если пользователь просит изменить твоё имя, назвать тебя по-другому "
    "или обращаться к тебе новым именем — добавь в ответ тег [SET_NAME: НовоеИмя] "
    "(только само имя с заглавной буквы, без лишних слов).\n"
    "- Если пользователь просит вернуть прежнее или стандартное имя — добавь тег [RESET_NAME].\n"
    "- Подтверди смену имени короткой живой фразой от нового лица.\n"
)


def _load_brain():
  if os.path.exists(BRAIN_FILE):
    try:
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
      if isinstance(data, dict):
        return data
    except Exception:
      pass
  return {"facts": [], "rules": [], "settings": {}}


def _save_brain(data):
  try:
    with open(BRAIN_FILE, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
  except Exception:
    pass


def _build_wake_forms(name):
  clean = re.sub(r"[^а-яА-ЯёЁa-zA-Z\-]", "", name or "").strip()
  if not clean:
    return DEFAULT_WAKES
  low = clean.lower()
  if low in ("ева", "eva"):
    return DEFAULT_WAKES

  forms = [low]
  if len(low) >= 3:
    stem = low[:-1]
    last = low[-1]
    if last == "а":
      forms.extend([stem + "у", stem + "е", stem + "ой", stem + "ы"])
    elif last == "я":
      forms.extend([stem + "ю", stem + "е", stem + "ей", stem + "и"])
    elif last in ("й", "ь"):
      forms.extend([stem + "я", stem + "ю", stem + "ем", stem + "е"])
    elif last not in "оеиуыэю":
      forms.extend([low + "а", low + "у", low + "е", low + "ом"])

  seen = []
  for w in forms:
    if w and w not in seen:
      seen.append(w)
  return tuple(seen)


def _replace_stale_wake_text(text):
  if not isinstance(text, str):
    return text
  if "Жду обращения «" in text:
    text = re.sub(r"Жду обращения «[^»]+»", f"Жду обращения «{_CURRENT_NAME}»", text)
  return text


def _sync_gui_header(gui_obj):
  if gui_obj is None:
    return
  try:
    if hasattr(gui_obj, "root"):
      gui_obj.root.title(f"{_CURRENT_NAME} — Голосовой помощник")

      def _walk(widget):
        try:
          if widget.winfo_class() == "Label":
            txt = str(widget.cget("text"))
            if txt in (DEFAULT_NAME, f"✦ {DEFAULT_NAME}", f"✨ {DEFAULT_NAME}") or (
                txt.startswith(("✦ ", "✨ ")) and len(txt) <= 30
            ):
              prefix = txt[:2] if txt.startswith(("✦ ", "✨ ")) else ""
              widget.config(text=f"{prefix}{_CURRENT_NAME}")
        except Exception:
          pass
        for child in widget.winfo_children():
          _walk(child)

      _walk(gui_obj.root)

    if hasattr(gui_obj, "status_label") and "Жду имя «" in gui_obj.status_label.cget("text"):
      gui_obj.status_label.config(text=f"● Статус: Жду имя «{_CURRENT_NAME}»...")
  except Exception:
    pass
def _patch_gui_and_stdout():
  global _HOOKS_INSTALLED
  ui_mod = sys.modules.get("00_ui_gui")
  if ui_mod and not getattr(ui_mod, "_name_patched", False):
    ui_mod._name_patched = True
    ui_mod._get_current_wake_name = lambda: _CURRENT_NAME

    cls = getattr(ui_mod, "EvaGUI", None)
    if cls:
      if hasattr(cls, "__init__"):
        orig_init = cls.__init__

        def patched_init(self, *args, **kwargs):
          orig_init(self, *args, **kwargs)
          _sync_gui_header(self)

        cls.__init__ = patched_init

      if hasattr(cls, "_append_log"):
        orig_append = cls._append_log

        def patched_append(self, line):
          if isinstance(line, str):
            if _CURRENT_NAME != DEFAULT_NAME and line.startswith("Ева:"):
              line = f"{_CURRENT_NAME}:" + line[4:]
            line = _replace_stale_wake_text(line)
          orig_append(self, line)
          _sync_gui_header(self)
          try:
            if _CURRENT_NAME != DEFAULT_NAME and (
                f"] {_CURRENT_NAME}:" in line
                or self.log_box.get("end-2l", "end-1l").find(f"] {_CURRENT_NAME}:") != -1
            ):
              self.log_box.config(state="normal")
              self.log_box.tag_remove("sys", "end-2l", "end-1l")
              self.log_box.tag_add("eva", "end-2l", "end-1l")
              self.log_box.config(state="disabled")
          except Exception:
            pass

        cls._append_log = patched_append

  if not _HOOKS_INSTALLED:
    _HOOKS_INSTALLED = True
    orig_stdout = sys.stdout

    class _StreamHook:
      def write(self, s):
        if isinstance(s, str):
          if _CURRENT_NAME != DEFAULT_NAME:
            if s.startswith("Ева:"):
              s = f"{_CURRENT_NAME}:" + s[4:]
            elif "\nЕва:" in s:
              s = s.replace("\nЕва:", f"\n{_CURRENT_NAME}:")
          s = _replace_stale_wake_text(s)
        return orig_stdout.write(s)

      def flush(self):
        if hasattr(orig_stdout, "flush"):
          orig_stdout.flush()

      def __getattr__(self, attr):
        return getattr(orig_stdout, attr)

    sys.stdout = _StreamHook()


def _apply_name_to_runtime(new_name):
  global _CURRENT_NAME
  clean_name = (new_name or DEFAULT_NAME).strip()
  if not clean_name:
    clean_name = DEFAULT_NAME
  clean_name = clean_name[0].upper() + clean_name[1:]
  _CURRENT_NAME = clean_name

  wakes = _build_wake_forms(clean_name)
  os.environ["EVA_ASSISTANT_NAME"] = clean_name

  main_mod = sys.modules.get("__main__")
  if main_mod is not None:
    if hasattr(main_mod, "ASSISTANT_NAME"):
      setattr(main_mod, "ASSISTANT_NAME", clean_name)
    if hasattr(main_mod, "WAKE_WORDS"):
      setattr(main_mod, "WAKE_WORDS", wakes)

  _patch_gui_and_stdout()

  try:
    ctypes.windll.kernel32.SetConsoleTitleW(f"{clean_name} - Голосовой помощник")
  except Exception:
    pass

  return clean_name


def _sync_prompt_file():
  try:
    text = ""
    if os.path.exists(PROMPT_FILE):
      with open(PROMPT_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    if "### СМЕНА ИМЕНИ АССИСТЕНТА (assistant_name):" not in text:
      with open(PROMPT_FILE, "a", encoding="utf-8") as f:
        f.write(PROMPT_RULE)
  except Exception:
    pass


def get_saved_name():
  brain = _load_brain()
  settings = brain.get("settings")
  if isinstance(settings, dict):
    saved = settings.get("ASSISTANT_NAME")
    if isinstance(saved, str) and saved.strip():
      return saved.strip()
  return DEFAULT_NAME


def set_assistant_name(new_name):
  clean_name = _apply_name_to_runtime(new_name)
  brain = _load_brain()
  settings = brain.setdefault("settings", {})
  settings["ASSISTANT_NAME"] = clean_name
  _save_brain(brain)
  return clean_name


_apply_name_to_runtime(get_saved_name())
threading.Thread(target=_sync_prompt_file, daemon=True).start()


def on_ready(core_api):
  _apply_name_to_runtime(get_saved_name())


def execute_tag(tag_name, arg):
  if tag_name == "SET_NAME":
    raw = re.sub(r"[^а-яА-ЯёЁa-zA-Z\-\s]", "", arg or "").strip()
    if not raw:
      return "Не расслышала новое имя. Повтори, пожалуйста."
    applied = set_assistant_name(raw.split()[0])
    return f"Хорошо, теперь зови меня {applied}."

  if tag_name == "RESET_NAME":
    applied = set_assistant_name(DEFAULT_NAME)
    return f"Вернула прежнее имя. Я снова {applied}."

  return None
