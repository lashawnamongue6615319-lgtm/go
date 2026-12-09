import os
import sys
import time
import threading
import tkinter as tk

RED_COLOR = "#ff5555"  # Яркий читаемый красный для тёмного фона


def _recolor_chat_widget(widget: tk.Text):
    if getattr(widget, "_eva_red_recolored", False):
        return
    widget._eva_red_recolored = True

    # 1. Меняем базовый цвет текста по умолчанию в окне чата на красный
    # (всё, что не имеет отдельного тега для реплик Вы/Ева, станет красным)
    try:
        widget.configure(foreground=RED_COLOR)
    except Exception:
        pass

    # 2. Перекрашиваем стандартные системные теги, если 00_ui_gui.py их использует
    sys_tag_names = ("sys", "system", "info", "log", "default", "muted", "gray", "grey", "time", "timestamp")
    for tag in sys_tag_names:
        try:
            widget.tag_configure(tag, foreground=RED_COLOR)
        except Exception:
            pass

    # 3. Также проверяем все уже созданные в виджете теги:
    # если тег не относится к user/eva/memory/error/link — красим в красный
    keep_prefixes = ("user", "eva", "bot", "ai", "assistant", "mem", "orange", "link", "url", "sel", "err")
    try:
        for tag in widget.tag_names():
            low = tag.lower()
            if not any(low.startswith(p) or p in low for p in keep_prefixes):
                widget.tag_configure(tag, foreground=RED_COLOR)
    except Exception:
        pass


def _find_and_patch_ui():
    # Делаем несколько проходов в течение 15 секунд, чтобы поймать момент,
    # когда 00_ui_gui.py уже создал окно и зарегистрировал все свои теги
    for attempt in range(30):
        time.sleep(0.5)
        try:
            root = tk._default_root
            if root is None:
                for mod in list(sys.modules.values()):
                    if mod and getattr(mod, "root", None) is not None:
                        root = getattr(mod, "root")
                        break

            if root is not None:
                def apply_patch():
                    def walk(w):
                        if isinstance(w, tk.Text):
                            # Не трогаем поле ввода (оно editable / NORMAL и маленькой высоты)
                            try:
                                is_disabled = str(w.cget("state")) == "disabled"
                                h = int(w.cget("height"))
                                if is_disabled or h > 5:
                                    _recolor_chat_widget(w)
                            except Exception:
                                pass
                        for child in w.winfo_children():
                            walk(child)
                    walk(root)

                root.after(0, apply_patch)
                if attempt >= 6:
                    return
        except Exception:
            pass


def execute_tag(tag_name: str, arg: str = "") -> bool:
    return False


if os.environ.get("EVA_SYS_RED_INIT") != "1":
    os.environ["EVA_SYS_RED_INIT"] = "1"
    threading.Thread(target=_find_and_patch_ui, daemon=True).start()
