import ctypes
from ctypes import wintypes
import importlib.util
import os
import re
import shutil
import sys
import threading
import time

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "🧩 УСТАНОВКА МОДУЛЕЙ",
    [
        "• Выделите один или несколько .py файлов в Проводнике и нажмите Ctrl+C",
        "• Скажите: «Ева, добавь модули» или «Ева, установи плагин»",
    ],
)

PLUGIN_PROMPT_BLOCK = (
    "\n\nУСТАНОВКА И ОБНОВЛЕНИЕ ПЛАГИНОВ И МОДУЛЕЙ: <!-- INSTALL_PLUGIN_V3 -->\n"
    "- На ЛЮБУЮ просьбу, связанную с добавлением, установкой, обновлением,"
    " заменой, загрузкой или подключением одного или нескольких модулей /"
    " плагинов («добавь модуль», «добавь модули», «обнови модуль», «обнови"
    " модули», «установи плагин», «установи плагины», «загрузи модули»,"
    " «подключи плагин», «замени модуль», «подхвати новые модули» и любые"
    " похожие формулировки) — ВСЕГДА выводи тег [INSTALL_PLUGIN] и коротко"
    " подтверди.\n"
)

CF_HDROP = 15
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.restype = wintypes.BOOL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
shell32.DragQueryFileW.argtypes = [
    wintypes.HANDLE,
    wintypes.UINT,
    wintypes.LPWSTR,
    wintypes.UINT,
]
shell32.DragQueryFileW.restype = wintypes.UINT


def _inject_prompt_rules() -> bool:
    if not os.path.exists(PROMPT_FILE):
        return False
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()

        if "INSTALL_PLUGIN_V3" in content:
            return True

        cleaned_lines = []
        skip_block = False
        for line in content.splitlines():
            if line.strip().startswith("УСТАНОВКА"):
                skip_block = True
                continue
            if skip_block and line.startswith("- "):
                continue
            skip_block = False
            if "[INSTALL_PLUGIN]" in line:
                continue
            cleaned_lines.append(line)

        base_text = "\n".join(cleaned_lines).rstrip()
        with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(base_text + PLUGIN_PROMPT_BLOCK)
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


def _speak(text: str):
    if not text:
        return
    print(f"🧩 {text}", flush=True)
    main_mod = sys.modules.get("__main__")
    speak_fn = getattr(main_mod, "speak_sync", None) if main_mod else None
    if callable(speak_fn):
        try:
            speak_fn(text)
        except Exception:
            pass


def _get_clipboard_files():
    files = []
    if not user32.OpenClipboard(None):
        return files
    try:
        h_drop = user32.GetClipboardData(CF_HDROP)
        if h_drop:
            ptr = kernel32.GlobalLock(h_drop)
            if ptr:
                try:
                    count = shell32.DragQueryFileW(ptr, 0xFFFFFFFF, None, 0)
                    for i in range(count):
                        length = shell32.DragQueryFileW(ptr, i, None, 0) + 1
                        buf = ctypes.create_unicode_buffer(length)
                        shell32.DragQueryFileW(ptr, i, buf, length)
                        files.append(buf.value)
                finally:
                    kernel32.GlobalUnlock(h_drop)
    finally:
        user32.CloseClipboard()
    return files


def _hot_load_plugin(filepath):
    mod_name = os.path.splitext(os.path.basename(filepath))[0]
    spec = importlib.util.spec_from_file_location(mod_name, filepath)
    if spec and spec.loader:
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)
        main_mod = sys.modules.get("__main__")
        if main_mod and hasattr(main_mod, "PLUGINS"):
            plugins_list = getattr(main_mod, "PLUGINS")
            if isinstance(plugins_list, list):
                plugins_list[:] = [
                    p for p in plugins_list if getattr(p, "__name__", "") != mod_name
                ]
                plugins_list.append(module)
        return module
    return None


def _register_tags_in_prompt(filepath, mod_name):
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            code = f.read()
        if "_ensure_prompt_rules" in code or "PROMPT_FILE" in code:
            return
        found_tags = sorted(
            set(re.findall(r"\[([A-Z0-9_]{3,}(?::[^\]]*)?)\]", code))
        )
        if not found_tags or not os.path.exists(PROMPT_FILE):
            return
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            prompt_text = f.read()
        new_lines = []
        for tag in found_tags:
            base_tag = tag.split(":")[0]
            if f"[{base_tag}" not in prompt_text:
                new_lines.append(f"- Модуль {mod_name}: [{tag}]")
        if new_lines:
            with open(PROMPT_FILE, "a", encoding="utf-8") as f:
                f.write("\nДОПОЛНИТЕЛЬНЫЙ НАВЫК:\n" + "\n".join(new_lines) + "\n")
    except Exception as e:
        print(f"[Предупреждение обновления промпта]: {e}")


def execute_tag(tag_name, arg=""):
    if tag_name != "INSTALL_PLUGIN":
        return False

    files = _get_clipboard_files()
    py_files = [
        f for f in files if f.lower().endswith(".py") and os.path.isfile(f)
    ]

    if not py_files:
        _speak(
            "В буфере обмена нет скопированных питон-файлов. Выделите модули в проводнике и нажмите Ctrl+C."
        )
        return True

    os.makedirs(PLUGINS_DIR, exist_ok=True)
    installed = []

    for src in py_files:
        filename = os.path.basename(src)
        dst = os.path.join(PLUGINS_DIR, filename)
        try:
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.move(src, dst)
            _hot_load_plugin(dst)
            _register_tags_in_prompt(dst, os.path.splitext(filename)[0])
            installed.append(filename)
        except Exception as e:
            print(f"[Ошибка установки плагина {filename}]: {e}")

    if installed:
        names = ", ".join(installed)
        print(f"🧩 Ева установила модули ({len(installed)} шт.): {names}", flush=True)
        if len(installed) == 1:
            _speak(f"Установила модуль {installed[0]}.")
        else:
            _speak(f"Установила {len(installed)} модулей: {names}.")

    return True


if os.environ.get("EVA_PLUGIN_INSTALLER_INIT") != "1":
    os.environ["EVA_PLUGIN_INSTALLER_INIT"] = "1"
    threading.Thread(target=_ensure_prompt_rules_worker, daemon=True).start()
