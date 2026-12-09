import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time

SKILL_HELP = (
    "🎬 ПЛЕЕР MPC-HC И ЗВУК",
    [
        "• «сделай громче / тише», «выключи звук»",
        "• «поставь фильм на паузу / сними с паузы»",
        "• «разверни на весь экран», «следующая / предыдущая серия»",
        "• «перемотай вперёд / назад на 30 секунд», «в начало»",
        "• «растяни / сузь картинку», «сдвинь кадр влево / вправо», «отцентруй»",
    ],
)

PROMPT_RULES = """
УПРАВЛЕНИЕ ЗВУКОМ И ПЛЕЕРОМ MPC-HC:
- Сделать громче (число шагов, по умолчанию 5): [VOL_UP: 5]
- Сделать тише (число шагов, по умолчанию 5): [VOL_DOWN: 5]
- Выключить или включить звук (Mute): [VOL_MUTE]
- Пауза / воспроизведение в плеере: [MPC_PAUSE]
- Во весь экран / выход из полноэкранного режима: [MPC_FULLSCREEN]
- Следующий файл / следующая серия / переключить серию вперёд: [MPC_NEXT]
- Предыдущий файл / предыдущая серия / переключить серию назад: [MPC_PREV]
- В начало видео: [MPC_START]
- Перемотка в секундах (положительное число — вперёд, отрицательное — назад): [MPC_SEEK: 15]
- Вернуть масштаб/положение кадра по центру: [MPC_CENTER]
- Изменить масштаб/ширину кадра (+20 увеличить, -20 уменьшить): [MPC_WIDTH: 20]
- Сдвинуть кадр (left или right и число шагов): [MPC_SHIFT: right 10]
"""

def _get_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def _inject_prompt_rules():
    prompt_path = os.path.join(_get_base_dir(), "prompt.txt")
    marker = "УПРАВЛЕНИЕ ЗВУКОМ И ПЛЕЕРОМ MPC-HC:"
    for _ in range(120):
        if os.path.exists(prompt_path):
            try:
                with open(prompt_path, "r", encoding="utf-8") as f:
                    content = f.read()
                if marker not in content:
                    with open(prompt_path, "a", encoding="utf-8") as f:
                        f.write("\n" + PROMPT_RULES.strip() + "\n")
                elif "следующая серия" not in content:
                    content = content.replace(
                        "- Следующий файл в плейлисте: [MPC_NEXT]",
                        "- Следующий файл / следующая серия / переключить серию вперёд: [MPC_NEXT]",
                    ).replace(
                        "- Предыдущий файл в плейлисте: [MPC_PREV]",
                        "- Предыдущий файл / предыдущая серия / переключить серию назад: [MPC_PREV]",
                    )
                    with open(prompt_path, "w", encoding="utf-8") as f:
                        f.write(content)
                break
            except Exception:
                pass
        time.sleep(1.0)

threading.Thread(target=_inject_prompt_rules, daemon=True).start()

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_COMMAND = 0x0111
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

VK_NUMPAD5 = 0x65
VK_SHIFT = 0x10
VK_ALT = 0x12
VK_RETURN = 0x0D
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF

PLAYER_PROCESSES = {"mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe", "mpc-be.exe"}
def _find_and_focus_mpc_hc():
    found_hwnd = None

    def enum_windows_proc(hwnd, lParam):
        nonlocal found_hwnd
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h_proc = kernel32.OpenProcess(0x0400 | 0x0010, False, pid.value)
        if h_proc:
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(260)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                exe_name = buf.value.split("\\")[-1].lower()
                if exe_name in PLAYER_PROCESSES:
                    found_hwnd = hwnd
                    kernel32.CloseHandle(h_proc)
                    return False
            kernel32.CloseHandle(h_proc)
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_windows_proc), 0)

    if found_hwnd:
        if user32.IsIconic(found_hwnd):
            user32.ShowWindow(found_hwnd, 9)
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()
        if fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
            user32.SetForegroundWindow(found_hwnd)
            user32.AttachThreadInput(fg_tid, cur_tid, False)
        else:
            user32.SetForegroundWindow(found_hwnd)
        time.sleep(0.1)
        return found_hwnd
    return None

def _press_arrow(vk_code, times=1, delay=0.025):
    scan_code = user32.MapVirtualKeyW(vk_code, 0)
    for _ in range(times):
        user32.keybd_event(vk_code, scan_code, KEYEVENTF_EXTENDEDKEY, 0)
        time.sleep(delay)
        user32.keybd_event(vk_code, scan_code, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        time.sleep(delay)

def _press_shift_arrow(vk_code, times=1, delay=0.015):
    scan_shift = user32.MapVirtualKeyW(VK_SHIFT, 0)
    scan_arrow = user32.MapVirtualKeyW(vk_code, 0)
    user32.keybd_event(VK_SHIFT, scan_shift, 0, 0)
    time.sleep(0.02)
    for _ in range(times):
        user32.keybd_event(vk_code, scan_arrow, KEYEVENTF_EXTENDEDKEY, 0)
        time.sleep(delay)
        user32.keybd_event(vk_code, scan_arrow, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        time.sleep(delay)
    user32.keybd_event(VK_SHIFT, scan_shift, KEYEVENTF_KEYUP, 0)

def _press_key(vk_code, times=1, delay=0.02):
    scan_code = user32.MapVirtualKeyW(vk_code, 0)
    for _ in range(times):
        user32.keybd_event(vk_code, scan_code, 0, 0)
        time.sleep(delay)
        user32.keybd_event(vk_code, scan_code, KEYEVENTF_KEYUP, 0)
        time.sleep(delay)

def _press_alt_enter():
    scan_alt = user32.MapVirtualKeyW(VK_ALT, 0)
    scan_enter = user32.MapVirtualKeyW(VK_RETURN, 0)
    user32.keybd_event(VK_ALT, scan_alt, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(VK_RETURN, scan_enter, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(VK_RETURN, scan_enter, KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)
    user32.keybd_event(VK_ALT, scan_alt, KEYEVENTF_KEYUP, 0)

def _parse_int(val, default):
    try:
        return int(str(val).strip())
    except ValueError:
        return default

def execute_tag(tag_name, arg=""):
    """Исполняет команды мозга для MPC-HC и громкости."""
    tag_name = str(tag_name or "").strip().upper()
    arg = str(arg or "").strip()

    if tag_name == "VOL_UP":
        count = _parse_int(arg, 5)
        _press_key(VK_VOLUME_UP, times=max(1, min(abs(count), 50)))
        return True

    if tag_name == "VOL_DOWN":
        count = _parse_int(arg, 5)
        _press_key(VK_VOLUME_DOWN, times=max(1, min(abs(count), 50)))
        return True

    if tag_name == "VOL_MUTE":
        _press_key(VK_VOLUME_MUTE, times=1)
        return True

    if not tag_name.startswith("MPC_"):
        return False

    hwnd = _find_and_focus_mpc_hc()
    if not hwnd:
        print("🎬 Плеер MPC-HC не найден среди открытых окон.")
        return True

    if tag_name == "MPC_PAUSE":
        _press_key(VK_SPACE, times=1)
    elif tag_name == "MPC_FULLSCREEN":
        _press_alt_enter()
    elif tag_name in ("MPC_NEXT", "MPC_NEXT_EPISODE"):
        # Внутренняя команда MPC-HC: ID_NAVIGATE_SKIPFORWARD (920) / Next File (922)
        user32.PostMessageW(hwnd, WM_COMMAND, 922, 0)
        time.sleep(0.03)
        _press_arrow(VK_NEXT, times=1)
    elif tag_name in ("MPC_PREV", "MPC_PREV_EPISODE"):
        # Внутренняя команда MPC-HC: Previous File (921)
        user32.PostMessageW(hwnd, WM_COMMAND, 921, 0)
        time.sleep(0.03)
        _press_arrow(VK_PRIOR, times=1)
    elif tag_name == "MPC_START":
        _press_arrow(VK_HOME, times=1)
    elif tag_name == "MPC_CENTER":
        _press_key(VK_NUMPAD5, times=1)
    elif tag_name == "MPC_SEEK":
        val = _parse_int(arg, 15)
        arrow = VK_LEFT if val < 0 else VK_RIGHT
        _press_shift_arrow(arrow, times=min(abs(val), 600))
    elif tag_name == "MPC_WIDTH":
        val = _parse_int(arg, 20)
        arrow = VK_DOWN if val < 0 else VK_UP
        _press_arrow(arrow, times=min(abs(val), 200))
    elif tag_name == "MPC_SHIFT":
        parts = arg.split()
        direction = parts[0].lower() if parts else "right"
        count = _parse_int(parts[1], 10) if len(parts) > 1 else 10
        arrow = VK_LEFT if direction == "left" else VK_RIGHT
        _press_arrow(arrow, times=min(abs(count), 200))

    return True
