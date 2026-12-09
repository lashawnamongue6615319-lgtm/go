import ctypes
from ctypes import wintypes
import os
import re
import sys
import threading
import time

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "⌨️ УПРАВЛЕНИЕ КЛАВИАТУРОЙ",
    [
        "• «Нажми Enter / Пробел / Escape / F5» — одиночное нажатие любой клавиши",
        "• «Нажми Alt+Tab / Ctrl+Z / Win+D / Alt+F4» — любые горячие сочетания",
        "• «Нажми стрелку вниз 5 раз» — серия нажатий клавиши",
        "• «Зажми W на 3 секунды» — удержание клавиши на заданное время",
    ],
)

PROMPT_BLOCK_START = "# === KEYBOARD_CONTROL_RULES ==="
PROMPT_BLOCK_END = "# === END_KEYBOARD_CONTROL_RULES ==="

KEYBOARD_PROMPT_RULES = f"""{PROMPT_BLOCK_START}
УПРАВЛЕНИЕ КЛАВИАТУРОЙ (НАЖАТИЕ ЛЮБЫХ КЛАВИШ И СОЧЕТАНИЙ):
Ты знаешь все клавиши клавиатуры (A-Z, 0-9, F1-F24, enter, escape, space, tab, backspace, delete, insert, home, end, page_up, page_down, up, down, left, right, caps_lock, num_lock, scroll_lock, print_screen, pause, win, menu, ctrl, alt, shift, num0-num9, volume_up, volume_down, volume_mute, play_pause, next_track, prev_track).
1. Если пользователь просит нажать любую клавишу или комбинацию клавиш (например: «нажми энтер», «нажми пробел», «нажми эскейп», «нажми F5», «сверни все окна / win+d», «переключи окно / alt+tab», «закрой окно / alt+f4», «отмени / ctrl+z», «скопируй / ctrl+c», «вставь / ctrl+v», «сделай скриншот / print_screen», «стрелку вниз»):
   Ответь очень коротко (1–3 слова, например «Нажимаю» или «Готово») и добавь тег:
   [KEY_PRESS: клавиша_или_комбинация]
   Примеры: [KEY_PRESS: enter], [KEY_PRESS: space], [KEY_PRESS: alt+tab], [KEY_PRESS: ctrl+shift+esc], [KEY_PRESS: win+d], [KEY_PRESS: f11]
2. Если пользователь просит нажать клавишу несколько раз подряд (например: «нажми стрелку вниз 5 раз», «нажми backspace 3 раза»):
   Ответь коротко и добавь тег: [KEY_REPEAT: клавиша | количество]
   Пример: [KEY_REPEAT: down | 5]
3. Если пользователь просит зажать и удерживать клавишу некоторое время (например: «зажми пробел на 2 секунды», «удерживай W 4 секунды»):
   Ответь коротко и добавь тег: [KEY_HOLD: клавиша | секунды]
   Пример: [KEY_HOLD: w | 4]
{PROMPT_BLOCK_END}"""


def _ensure_prompt_rules():
  for _ in range(30):
    if os.path.exists(PROMPT_FILE):
      try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
          content = f.read()
        pattern = re.compile(
            re.escape(PROMPT_BLOCK_START) + r".*?" + re.escape(PROMPT_BLOCK_END),
            re.DOTALL,
        )
        if pattern.search(content):
          updated = pattern.sub(KEYBOARD_PROMPT_RULES, content)
        else:
          updated = content.rstrip() + "\n\n" + KEYBOARD_PROMPT_RULES + "\n"
        if updated != content:
          with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(updated)
        return
      except Exception:
        pass
    time.sleep(2.0)


# Полная таблица виртуальных кодов клавиш Windows (VK_*)
VK_MAP = {
    # Модификаторы
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1, "шифт": 0x10,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3, "ктрл": 0x11, "контрол": 0x11,
    "alt": 0x12, "lalt": 0xA4, "ralt": 0xA5, "альт": 0x12,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "windows": 0x5B, "вин": 0x5B, "пуск": 0x5B,
    "menu": 0x5D, "apps": 0x5D, "контекст": 0x5D,

    # Основные управляющие клавиши
    "backspace": 0x08, "back": 0x08, "бэкспейс": 0x08, "стереть": 0x08,
    "tab": 0x09, "таб": 0x09,
    "enter": 0x0D, "return": 0x0D, "энтер": 0x0D, "ввод": 0x0D,
    "pause": 0x13, "break": 0x13, "пауза": 0x13,
    "caps": 0x14, "capslock": 0x14, "caps_lock": 0x14, "капс": 0x14, "капслок": 0x14,
    "esc": 0x1B, "escape": 0x1B, "эскейп": 0x1B, "отмена": 0x1B,
    "space": 0x20, "spacebar": 0x20, "пробел": 0x20,

    # Навигация и стрелки
    "pageup": 0x21, "page_up": 0x21, "pgup": 0x21, "страница_вверх": 0x21,
    "pagedown": 0x22, "page_down": 0x22, "pgdn": 0x22, "страница_вниз": 0x22,
    "end": 0x23, "энд": 0x23, "конец": 0x23,
    "home": 0x24, "хоум": 0x24, "домой": 0x24,
    "left": 0x25, "arrow_left": 0x25, "влево": 0x25, "стрелка_влево": 0x25,
    "up": 0x26, "arrow_up": 0x26, "вверх": 0x26, "стрелка_вверх": 0x26,
    "right": 0x27, "arrow_right": 0x27, "вправо": 0x27, "стрелка_вправо": 0x27,
    "down": 0x28, "arrow_down": 0x28, "вниз": 0x28, "стрелка_вниз": 0x28,
    "select": 0x29,
    "print": 0x2A,
    "execute": 0x2B,
    "printscreen": 0x2C, "print_screen": 0x2C, "prtsc": 0x2C, "prtscr": 0x2C, "скриншот": 0x2C,
    "insert": 0x2D, "ins": 0x2D, "инсерт": 0x2D,
    "delete": 0x2E, "del": 0x2E, "делит": 0x2E, "удалить": 0x2E,
    "help": 0x2F,

    # Локи и символы
    "numlock": 0x90, "num_lock": 0x90, "намлок": 0x90,
    "scrolllock": 0x91, "scroll_lock": 0x91, "скролллок": 0x91,
    ";": 0xBA, "semicolon": 0xBA, "точка_с_запятой": 0xBA,
    "=": 0xBB, "equal": 0xBB, "plus": 0xBB, "равно": 0xBB,
    ",": 0xBC, "comma": 0xBC, "запятая": 0xBC,
    "-": 0xBD, "minus": 0xBD, "dash": 0xBD, "минус": 0xBD,
    ".": 0xBE, "period": 0xBE, "dot": 0xBE, "точка": 0xBE,
    "/": 0xBF, "slash": 0xBF, "слэш": 0xBF,
    "`": 0xC0, "tilde": 0xC0, "grave": 0xC0, "тильда": 0xC0, "ё": 0xC0,
    "[": 0xDB, "lbracket": 0xDB,
    "\\": 0xDC, "backslash": 0xDC,
    "]": 0xDD, "rbracket": 0xDD,
    "'": 0xDE, "quote": 0xDE, "apostrophe": 0xDE, "кавычка": 0xDE,

    # Numpad
    "num0": 0x60, "numpad0": 0x60,
    "num1": 0x61, "numpad1": 0x61,
    "num2": 0x62, "numpad2": 0x62,
    "num3": 0x63, "numpad3": 0x63,
    "num4": 0x64, "numpad4": 0x64,
    "num5": 0x65, "numpad5": 0x65,
    "num6": 0x66, "numpad6": 0x66,
    "num7": 0x67, "numpad7": 0x67,
    "num8": 0x68, "numpad8": 0x68,
    "num9": 0x69, "numpad9": 0x69,
    "multiply": 0x6A, "num_multiply": 0x6A,
    "add": 0x6B, "num_add": 0x6B,
    "subtract": 0x6D, "num_subtract": 0x6D,
    "decimal": 0x6E, "num_decimal": 0x6E,
    "divide": 0x6F, "num_divide": 0x6F,

    # Мультимедиа и браузерные клавиши
    "volume_mute": 0xAD, "mute": 0xAD, "без_звука": 0xAD,
    "volume_down": 0xAE, "vol_down": 0xAE, "тише": 0xAE,
    "volume_up": 0xAF, "vol_up": 0xAF, "громче": 0xAF,
    "next_track": 0xB0, "media_next": 0xB0, "следующий_трек": 0xB0,
    "prev_track": 0xB1, "media_prev": 0xB1, "предыдущий_трек": 0xB1,
    "media_stop": 0xB2,
    "play_pause": 0xB3, "media_play_pause": 0xB3, "плей_пауза": 0xB3,
}
# Добавляем A-Z, 0-9 и F1-F24
for _ch in "abcdefghijklmnopqrstuvwxyz":
  VK_MAP[_ch] = ord(_ch.upper())

for _digit in "0123456789":
  VK_MAP[_digit] = ord(_digit)

for _f in range(1, 25):
  VK_MAP[f"f{_f}"] = 0x70 + (_f - 1)

# Клавиши, требующие флага KEYEVENTF_EXTENDEDKEY в Windows SendInput
EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24,  # PageUp, PageDown, End, Home
    0x25, 0x26, 0x27, 0x28,  # Left, Up, Right, Down
    0x2C, 0x2D, 0x2E,        # PrintScreen, Insert, Delete
    0x5B, 0x5C, 0x5D,        # LWin, RWin, Apps/Menu
    0x90, 0x6F,              # NumLock, Numpad Divide
    0xAD, 0xAE, 0xAF,        # Volume Mute/Down/Up
    0xB0, 0xB1, 0xB2, 0xB3,  # Media Next/Prev/Stop/PlayPause
}

user32 = ctypes.windll.user32

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002


class _KEYBDINPUT(ctypes.Structure):
  _fields_ = [
      ("wVk", wintypes.WORD),
      ("wScan", wintypes.WORD),
      ("dwFlags", wintypes.DWORD),
      ("time", wintypes.DWORD),
      ("dwExtraInfo", ctypes.c_void_p),
  ]


class _MOUSEINPUT(ctypes.Structure):
  _fields_ = [
      ("dx", wintypes.LONG),
      ("dy", wintypes.LONG),
      ("mouseData", wintypes.DWORD),
      ("dwFlags", wintypes.DWORD),
      ("time", wintypes.DWORD),
      ("dwExtraInfo", ctypes.c_void_p),
  ]


class _HARDWAREINPUT(ctypes.Structure):
  _fields_ = [
      ("uMsg", wintypes.DWORD),
      ("wParamL", wintypes.WORD),
      ("wParamH", wintypes.WORD),
  ]


class _INPUT_UNION(ctypes.Union):
  _fields_ = [
      ("ki", _KEYBDINPUT),
      ("mi", _MOUSEINPUT),
      ("hi", _HARDWAREINPUT),
  ]


class _INPUT(ctypes.Structure):
  _fields_ = [
      ("type", wintypes.DWORD),
      ("union", _INPUT_UNION),
  ]


def _send_vk(vk: int, key_up: bool = False):
  flags = KEYEVENTF_KEYUP if key_up else 0
  if vk in EXTENDED_VKS:
    flags |= KEYEVENTF_EXTENDEDKEY
  scan = user32.MapVirtualKeyW(vk, 0)
  inp = _INPUT(type=INPUT_KEYBOARD)
  inp.union.ki = _KEYBDINPUT(
      wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None
  )
  user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _resolve_vk(token: str) -> int | None:
  cleaned = token.strip().lower().replace(" ", "_")
  cleaned = re.sub(r"^(клавишу|клавиша|кнопку|кнопка)_+", "", cleaned)
  return VK_MAP.get(cleaned)


def _press_combo(combo_str: str) -> bool:
  parts = [p.strip() for p in re.split(r"\s*\+\s*", combo_str) if p.strip()]
  if not parts:
    return False

  vks = []
  for part in parts:
    vk = _resolve_vk(part)
    if vk is None:
      print(f"[Keyboard] Неизвестная клавиша: {part}")
      return False
    vks.append(vk)

  for vk in vks:
    _send_vk(vk, key_up=False)
    time.sleep(0.025)

  time.sleep(0.04)

  for vk in reversed(vks):
    _send_vk(vk, key_up=True)
    time.sleep(0.025)

  print(f"[Keyboard] Нажато: {' + '.join(parts)}")
  return True


def _repeat_key(combo_str: str, count: int):
  count = max(1, min(count, 100))
  for _ in range(count):
    if not _press_combo(combo_str):
      break
    time.sleep(0.05)


def _hold_key(combo_str: str, duration: float):
  duration = max(0.1, min(duration, 30.0))
  parts = [p.strip() for p in re.split(r"\s*\+\s*", combo_str) if p.strip()]
  vks = [_resolve_vk(p) for p in parts]
  if not vks or any(vk is None for vk in vks):
    print(f"[Keyboard] Не удалось удержать: {combo_str}")
    return

  for vk in vks:
    _send_vk(vk, key_up=False)
    time.sleep(0.02)

  print(f"[Keyboard] Удерживаю {combo_str} ({duration} сек.)...")
  time.sleep(duration)

  for vk in reversed(vks):
    _send_vk(vk, key_up=True)
    time.sleep(0.02)


def execute_tag(tag_name: str, arg: str = "") -> bool:
  if tag_name == "KEY_PRESS":
    if arg.strip():
      threading.Thread(
          target=_press_combo, args=(arg.strip(),), daemon=True
      ).start()
    return True

  if tag_name == "KEY_REPEAT":
    if "|" in arg:
      key_part, count_part = arg.split("|", 1)
      digits = re.search(r"\d+", count_part)
      count = int(digits.group(0)) if digits else 1
      threading.Thread(
          target=_repeat_key, args=(key_part.strip(), count), daemon=True
      ).start()
    elif arg.strip():
      threading.Thread(
          target=_press_combo, args=(arg.strip(),), daemon=True
      ).start()
    return True

  if tag_name == "KEY_HOLD":
    if "|" in arg:
      key_part, sec_part = arg.split("|", 1)
      num = re.search(r"\d+(?:[.,]\d+)?", sec_part)
      sec = float(num.group(0).replace(",", ".")) if num else 1.0
      threading.Thread(
          target=_hold_key, args=(key_part.strip(), sec), daemon=True
      ).start()
    return True

  return False


if not getattr(sys, "_eva_keyboard_started", False):
  sys._eva_keyboard_started = True
  threading.Thread(target=_ensure_prompt_rules, daemon=True).start()
