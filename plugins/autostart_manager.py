import os
import sys
import threading
import time
import winreg

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
ASSISTANT_SCRIPT = os.path.join(BASE_DIR, "assistant.py")

REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "EvaVoiceAssistant"

PLUGIN_PROMPT_BLOCK = (
    "\n\nАВТОЗАПУСК ПРИ ВКЛЮЧЕНИИ ПК:\n"
    "- Если пользователь просит добавить тебя в автозагрузку или включаться"
    " при запуске компьютера/Windows — выведи СТРОГО ТОЛЬКО тег [AUTOSTART_ON]"
    " без единого слова от себя!\n"
    "- Если пользователь просит убрать тебя из автозагрузки или отключить"
    " автозапуск — выведи СТРОГО ТОЛЬКО тег [AUTOSTART_OFF] без единого слова"
    " от себя!\n"
    "- Если пользователь спрашивает, стоишь ли ты в автозагрузке или включён"
    " ли автозапуск — выведи СТРОГО ТОЛЬКО тег [AUTOSTART_STATUS] без единого"
    " слова от себя!\n"
)


def _inject_prompt_rules() -> bool:
  if not os.path.exists(PROMPT_FILE):
    return False
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if (
        "[AUTOSTART_ON]" in content
        and "[AUTOSTART_OFF]" in content
        and "[AUTOSTART_STATUS]" in content
    ):
      return True

    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(content.rstrip() + PLUGIN_PROMPT_BLOCK)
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


def _speak(text: str):
  print(f"⚙️ {text}", flush=True)
  main_mod = sys.modules.get("__main__")
  speak_fn = getattr(main_mod, "speak_sync", None) if main_mod else None
  if callable(speak_fn):
    try:
      speak_fn(text)
    except Exception:
      pass


def _build_launch_command() -> str:
  if getattr(sys, "frozen", False):
    exe_path = os.path.abspath(sys.executable)
    return f'cmd /c cd /d "{BASE_DIR}" && start "" "{exe_path}"'

  py_exe = os.path.abspath(sys.executable)
  py_dir = os.path.dirname(py_exe)
  pythonw = os.path.join(py_dir, "pythonw.exe")
  runner = pythonw if os.path.exists(pythonw) else py_exe
  script = os.path.abspath(ASSISTANT_SCRIPT)
  return f'cmd /c cd /d "{BASE_DIR}" && start "" "{runner}" "{script}"'


def _set_autostart(enable: bool) -> tuple[bool, str]:
  try:
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE
    ) as key:
      if enable:
        cmd = _build_launch_command()
        winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, cmd)
        return True, "Автозапуск включён. Теперь я буду запускаться вместе с Windows."
      try:
        winreg.DeleteValue(key, APP_REG_NAME)
        return True, "Автозапуск отключён. Я убрала себя из автозагрузки."
      except FileNotFoundError:
        return True, "Автозапуск и так был отключён."
  except Exception as e:
    return False, f"Не удалось изменить настройки автозапуска: {e}"


def _check_autostart() -> bool:
  try:
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ
    ) as key:
      val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
      return bool(val)
  except FileNotFoundError:
    return False
  except Exception:
    return False


def execute_tag(tag_name: str, arg: str = "") -> bool:
  if tag_name == "AUTOSTART_ON":
    _, msg = _set_autostart(True)
    _speak(msg)
    return True

  if tag_name == "AUTOSTART_OFF":
    _, msg = _set_autostart(False)
    _speak(msg)
    return True

  if tag_name == "AUTOSTART_STATUS":
    if _check_autostart():
      _speak("Да, автозапуск сейчас включён.")
    else:
      _speak("Нет, сейчас я не стою в автозагрузке.")
    return True

  return False
