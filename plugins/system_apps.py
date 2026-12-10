import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
_restarting_flag = False

SKILL_HELP = (
    "ПРОГРАММЫ И СИСТЕМА WINDOWS",
    [
        "• «Открой терминал / блокнот / калькулятор / диспетчер задач» — запуск программ",
        "• «Выполни в терминале <команда>» — запуск команды в консоли",
        "• «Закрой <программа>» — завершение процесса",
        "• «Заблокируй экран / выключи / перезагрузи компьютер» — питание ПК",
        "• «Перезапустись / перезагрузи себя» — перезапуск помощника",
    ],
)

PROMPT_BLOCK_START = "# === SYSTEM_APPS_RULES ==="
PROMPT_BLOCK_END = "# === END_SYSTEM_APPS_RULES ==="

SYSTEM_PROMPT_RULES = f"""{PROMPT_BLOCK_START}
УПРАВЛЕНИЕ ПРОГРАММАМИ, ТЕРМИНАЛОМ И СИСТЕМОЙ WINDOWS:
ВАЖНЫЕ ПРАВИЛА ПОВЕДЕНИЯ:
- Если пользователь спрашивает «Как открыть / как запустить / как сделать что-то на компьютере» (например, «Как открыть терминал»), НЕ читай длинные пошаговые инструкции! Ответь одним коротким предложением и предложи сделать это сама: «Могу открыть терминал сама прямо сейчас — запускать?»
- В своей обычной речи (вне квадратных тегов) НИКОГДА не пиши английские слова, названия клавиш и расширений (не пиши cmd, Win+R, Enter, exe), потому что голосовой движок их вырезает. Пиши только по-русски.
- НИКОГДА не используй [KEY_PRESS] или [DICTATION_ONCE] для запуска программ или терминала! Используй только прямые системные теги:

1. ЗАПУСК ПРОГРАММЫ / ТЕРМИНАЛА / ПАПКИ: [APP_OPEN: имя_или_путь]
   - Терминал / командная строка -> [APP_OPEN: cmd] (или powershell / wt)
   - Проводник -> [APP_OPEN: explorer]
   - Блокнот -> [APP_OPEN: notepad]
   - Калькулятор -> [APP_OPEN: calc]
   - Диспетчер задач -> [APP_OPEN: taskmgr]
   - Настройки Windows -> [APP_OPEN: ms-settings:]
   - Панель управления -> [APP_OPEN: control]
   - Любая другая программа или путь -> [APP_OPEN: название_программы_или_путь]
2. ВЫПОЛНИТЬ КОМАНДУ В ТЕРМИНАЛЕ (в видимом окне консоли): [CMD_RUN: команда]
   - Например: [CMD_RUN: ipconfig] или [CMD_RUN: python --version]
3. ВЫПОЛНИТЬ КОМАНДУ В ФОНЕ (без окна): [CMD_SILENT: команда]
4. ЗАКРЫТЬ ПРОГРАММУ: [APP_CLOSE: имя_процесса]
   - Например: [APP_CLOSE: notepad] или [APP_CLOSE: chrome]
5. ПИТАНИЕ И БЛОКИРОВКА ПК: [SYS_POWER: действие]
   - Доступные действия: lock (блокировка экрана), sleep (спящий режим), reboot (перезагрузка ПК), shutdown (выключение ПК), cancel (отмена выключения/перезагрузки).
6. ПЕРЕЗАПУСК САМОГО ПОМОЩНИКА (ЕВЫ): [EVA_RESTART]
   - Используй ТОЛЬКО когда пользователь просит перезапустить или перезагрузить именно тебя («перезапустись», «перезагрузи себя», «перезапусти Еву»). Выводи ТОЛЬКО тег [EVA_RESTART] без какого-либо дополнительного текста! НЕ используй [SYS_POWER: reboot] для перезапуска самой программы!
{PROMPT_BLOCK_END}"""

APP_ALIASES = {
    "терминал": "cmd",
    "terminal": "cmd",
    "консоль": "cmd",
    "командная строка": "cmd",
    "командную строку": "cmd",
    "cmd": "cmd",
    "powershell": "powershell",
    "пауэршелл": "powershell",
    "wt": "wt",
    "проводник": "explorer",
    "explorer": "explorer",
    "блокнот": "notepad",
    "notepad": "notepad",
    "калькулятор": "calc",
    "calc": "calc",
    "диспетчер задач": "taskmgr",
    "taskmgr": "taskmgr",
    "панель управления": "control",
    "настройки": "ms-settings:",
    "параметры": "ms-settings:",
    "paint": "mspaint",
    "пейнт": "mspaint",
    "реестр": "regedit",
    "ножницы": "snippingtool",
}
RU_NAMES = {
    "cmd": "терминал",
    "cmd.exe": "терминал",
    "powershell": "терминал",
    "powershell.exe": "терминал",
    "wt": "терминал",
    "wt.exe": "терминал",
    "explorer": "проводник",
    "explorer.exe": "проводник",
    "notepad": "блокнот",
    "notepad.exe": "блокнот",
    "calc": "калькулятор",
    "calc.exe": "калькулятор",
    "calculatorapp.exe": "калькулятор",
    "taskmgr": "диспетчер задач",
    "taskmgr.exe": "диспетчер задач",
    "control": "панель управления",
    "ms-settings:": "настройки",
    "mspaint": "пейнт",
    "mspaint.exe": "пейнт",
    "chrome": "браузер",
    "chrome.exe": "браузер",
    "yandex": "браузер",
    "yandex.exe": "браузер",
    "telegram": "телеграм",
    "telegram.exe": "телеграм",
}


def _to_ru_name(raw_name):
  low = raw_name.strip().lower()
  if low in RU_NAMES:
    return RU_NAMES[low]
  clean = re.sub(r"\.exe$", "", raw_name.strip(), flags=re.IGNORECASE)
  if re.search(r"[а-яё]", clean, re.IGNORECASE):
    return clean
  return "программу"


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
          new_content = pattern.sub(SYSTEM_PROMPT_RULES, content)
        else:
          new_content = content.rstrip() + "\n\n" + SYSTEM_PROMPT_RULES + "\n"
        if new_content != content:
          with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(new_content)
        return
      except Exception:
        pass
    time.sleep(2)


threading.Thread(target=_sync_prompt_rules, daemon=True).start()


def _get_saved_app_path(app_name):
  if not os.path.exists(BRAIN_FILE):
    return None
  try:
    with open(BRAIN_FILE, "r", encoding="utf-8") as f:
      data = json.load(f)
    paths = data.get("settings", {}).get("APP_PATHS", {})
    path = paths.get(app_name.lower(), "").strip().strip('"')
    if path and os.path.exists(path):
      return path
  except Exception:
    pass
  return None


def _save_app_path(app_name, exe_path):
  try:
    data = {}
    if os.path.exists(BRAIN_FILE):
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        loaded = json.load(f)
      if isinstance(loaded, dict):
        data = loaded
    settings = data.setdefault("settings", {})
    app_paths = settings.setdefault("APP_PATHS", {})
    app_paths[app_name.lower()] = exe_path
    tmp_path = BRAIN_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
      json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, BRAIN_FILE)
  except Exception:
    pass
def _find_executable(name):
  saved = _get_saved_app_path(name)
  if saved:
    return saved

  found_in_path = shutil.which(name) or shutil.which(name + ".exe")
  if found_in_path:
    return found_in_path

  search_roots = [
      os.environ.get("ProgramFiles", r"C:\Program Files"),
      os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
      os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
      os.path.join(os.environ.get("APPDATA", ""), "Telegram Desktop"),
  ]
  target_low = name.lower().replace(".exe", "")

  for root in search_roots:
    if not root or not os.path.exists(root):
      continue
    for current_root, dirs, files in os.walk(root):
      depth = current_root[len(root) :].count(os.sep)
      if depth > 2:
        dirs[:] = []
        continue
      for file in files:
        if file.lower().endswith(".exe"):
          base = file[:-4].lower()
          if base == target_low or target_low in base:
            full_path = os.path.join(current_root, file)
            _save_app_path(name, full_path)
            return full_path
  return None


def _open_app(raw_target):
  target = raw_target.strip().strip('"').strip("'")
  if not target:
    return "Не указано, что нужно открыть."

  low = target.lower()
  mapped = APP_ALIASES.get(low, target)
  ru_label = (
      _to_ru_name(mapped)
      if _to_ru_name(mapped) != "программу"
      else _to_ru_name(target)
  )

  try:
    if mapped in ("cmd", "powershell", "wt"):
      subprocess.Popen(
          ["cmd.exe", "/c", "start", "", mapped],
          cwd=os.path.expanduser("~"),
          shell=False,
      )
      print(f"🖥️ Запущен терминал: {mapped}")
      return "Открываю терминал."

    if mapped.startswith("ms-settings:") or os.path.exists(mapped):
      os.startfile(mapped)
      print(f"🖥️ Открыто: {mapped}")
      return f"Открываю {ru_label}."

    exe_path = _find_executable(mapped)
    if exe_path:
      os.startfile(exe_path)
      print(f"🖥️ Запущена программа: {exe_path}")
      return f"Запускаю {ru_label}."

    os.startfile(mapped)
    print(f"🖥️ Запущено через систему: {mapped}")
    return f"Открываю {ru_label}."
  except Exception as e:
    print(f"[Ошибка запуска '{target}']: {e}")
    return f"Не удалось открыть {ru_label}."


def _run_cmd(command, visible=True):
  cmd_text = command.strip()
  if not cmd_text:
    return "Пустая команда."
  try:
    if visible:
      subprocess.Popen(
          ["cmd.exe", "/c", "start", "cmd.exe", "/k", cmd_text],
          cwd=os.path.expanduser("~"),
          shell=False,
      )
      print(f"💻 Команда в терминале: {cmd_text}")
      return "Выполняю команду в окне терминала."
    else:
      res = subprocess.run(
          cmd_text,
          shell=True,
          capture_output=True,
          text=True,
          encoding="cp866",
          errors="replace",
          timeout=15,
      )
      out = (res.stdout or res.stderr or "").strip()
      print(f"💻 Фоновая команда: {cmd_text} -> {out[:120]}")
      return out[:300] if out else "Команда выполнена."
  except Exception as e:
    print(f"[Ошибка выполнения команды]: {e}")
    return "Ошибка выполнения команды."


def _close_app(process_name):
  proc = process_name.strip().strip('"')
  if not proc:
    return "Не указано имя процесса."
  ru_label = _to_ru_name(proc)
  if not proc.lower().endswith(".exe"):
    proc += ".exe"
  try:
    res = subprocess.run(
        ["taskkill", "/F", "/IM", proc],
        capture_output=True,
        text=True,
        encoding="cp866",
        errors="replace",
    )
    if res.returncode == 0:
      print(f"🛑 Закрыт процесс: {proc}")
      return f"Закрыла {ru_label}."
    print(f"⚠️ Не удалось закрыть {proc}: {res.stderr.strip()}")
    return "Не нашла запущенную программу."
  except Exception as e:
    print(f"[Ошибка закрытия процесса]: {e}")
    return "Ошибка при закрытии программы."


def _power_action(action):
  act = action.strip().lower()
  try:
    if act == "lock":
      ctypes.windll.user32.LockWorkStation()
      return "Экран заблокирован."
    if act == "sleep":
      subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
      return "Перевожу компьютер в спящий режим."
    if act == "reboot":
      subprocess.Popen(["shutdown", "/r", "/t", "10"])
      return "Перезагрузка через десять секунд."
    if act == "shutdown":
      subprocess.Popen(["shutdown", "/s", "/t", "10"])
      return "Выключение через десять секунд."
    if act == "cancel":
      subprocess.Popen(["shutdown", "/a"])
      return "Выключение отменено."
    return "Неизвестное действие питания."
  except Exception as e:
    print(f"[Ошибка питания ПК]: {e}")
    return "Не удалось выполнить действие."


def _restart_eva():
  global _restarting_flag
  if _restarting_flag:
    return ""
  _restarting_flag = True

  def _worker():
    try:
      speak_fn = getattr(sys, "_eva_speak_sync", None)
      if callable(speak_fn):
        speak_fn("Перезапускаюсь.")
      else:
        time.sleep(0.5)
    except Exception:
      pass

    try:
      no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
      if getattr(sys, "frozen", False):
        target_cmd = f'start "" "{sys.executable}"'
      else:
        py_exe = sys.executable
        pyw_exe = re.sub(
            r"python\.exe$", "pythonw.exe", py_exe, flags=re.IGNORECASE
        )
        if os.path.exists(pyw_exe):
          py_exe = pyw_exe
        main_script = os.path.join(BASE_DIR, "assistant.py")
        target_cmd = f'start "" "{py_exe}" "{main_script}"'

      subprocess.Popen(
          f"cmd.exe /c timeout /t 1 /nobreak > nul && {target_cmd}",
          cwd=BASE_DIR,
          shell=True,
          creationflags=no_win,
      )
      print("🔄 Перезапуск Евы...")
    except Exception as e:
      print(f"[Ошибка перезапуска Евы]: {e}")
      return

    os._exit(0)

  threading.Thread(target=_worker, daemon=True).start()
  return ""


def execute_tag(tag_name, arg=""):
  if tag_name == "APP_OPEN":
    return _open_app(arg)
  if tag_name == "CMD_RUN":
    return _run_cmd(arg, visible=True)
  if tag_name == "CMD_SILENT":
    return _run_cmd(arg, visible=False)
  if tag_name == "APP_CLOSE":
    return _close_app(arg)
  if tag_name == "SYS_POWER":
    return _power_action(arg)
  if tag_name == "EVA_RESTART":
    return _restart_eva()
  return False
