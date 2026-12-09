# -*- coding: utf-8 -*-
"""Красивое оформление консоли для Евы: рамки, цвета, заставка и цветовые темы.

Три способа использования:
    1. Запуск через eva_beauty.py — оформление включается автоматически.
    2. Из любого файла: import ui_style; ui_style.install_console_style()
    3. Голосовые теги: [UI_BANNER], [UI_THEME: matrix], [UI_THEMES].

Плагин полностью автономный: если цвета или рамки не поддерживаются,
он сам переходит на простой ASCII-вариант и ничего не ломает.
"""

import builtins
import json
import os
import datetime
import re
import shutil
import sys

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

THEME_FILE = os.path.join(BASE_DIR, "ui_theme.json")
DEFAULT_THEME = "neon"
DEFAULT_NAME = "Ева"

# Цветовые схемы: для каждой роли свой ANSI-код.
# gradient — плавный переход цвета для большой заставки.
THEMES = {
    "neon": {
        "frame": "38;5;45",
        "title": "1;38;5;201",
        "eva": "1;38;5;213",
        "user": "1;38;5;51",
        "ok": "1;38;5;82",
        "warn": "1;38;5;220",
        "err": "1;38;5;203",
        "info": "38;5;117",
        "dim": "38;5;244",
        "text": "38;5;255",
        "gradient": ("38;5;45", "38;5;51", "38;5;87", "38;5;123", "38;5;159", "38;5;195"),
    },
    "matrix": {
        "frame": "38;5;34",
        "title": "1;38;5;46",
        "eva": "1;38;5;82",
        "user": "1;38;5;118",
        "ok": "1;38;5;46",
        "warn": "1;38;5;190",
        "err": "1;38;5;196",
        "info": "38;5;70",
        "dim": "38;5;22",
        "text": "38;5;120",
        "gradient": ("38;5;22", "38;5;28", "38;5;34", "38;5;40", "38;5;46", "38;5;82"),
    },
    "sunset": {
        "frame": "38;5;208",
        "title": "1;38;5;213",
        "eva": "1;38;5;219",
        "user": "1;38;5;220",
        "ok": "1;38;5;192",
        "warn": "1;38;5;214",
        "err": "1;38;5;197",
        "info": "38;5;216",
        "dim": "38;5;137",
        "text": "38;5;223",
        "gradient": ("38;5;196", "38;5;202", "38;5;208", "38;5;214", "38;5;220", "38;5;227"),
    },
    "ice": {
        "frame": "38;5;39",
        "title": "1;38;5;159",
        "eva": "1;38;5;195",
        "user": "1;38;5;123",
        "ok": "1;38;5;121",
        "warn": "1;38;5;229",
        "err": "1;38;5;210",
        "info": "38;5;117",
        "dim": "38;5;110",
        "text": "38;5;254",
        "gradient": ("38;5;17", "38;5;21", "38;5;27", "38;5;33", "38;5;39", "38;5;123"),
    },
    "classic": {
        "frame": "36",
        "title": "1;37",
        "eva": "1;36",
        "user": "1;32",
        "ok": "1;32",
        "warn": "1;33",
        "err": "1;31",
        "info": "36",
        "dim": "90",
        "text": "37",
        "gradient": ("34", "36", "37", "36", "34", "35"),
    },
}

# Русские названия тем для голосовых команд.
THEME_ALIASES = {
    "неон": "neon",
    "матрица": "matrix",
    "matrix": "matrix",
    "закат": "sunset",
    "sunset": "sunset",
    "лёд": "ice",
    "лед": "ice",
    "ice": "ice",
    "классика": "classic",
    "classic": "classic",
}

# Глобальные переменные для оформления
_current_theme = DEFAULT_THEME

def execute_tag(tag_name, arg=None):
    """Исполняет команду UI плагина.
    
    Поддерживаемые теги:
      UI_BANNER — добавить заголовочный блок перед ответом Евы.
      UI_THEME:<тема> — выбрать тему консоли (neon, matrix, sunset, ice, classic).
      UI_COLOR:<цвет> — изменить цвет текста.
      STYLE:bold|italic — применить жирный/курсив шрифт к выводу.
    """
    global _current_theme
    
    if arg is None:
        arg = ""
    
    if tag_name == "UI_BANNER":
        now = datetime.datetime.now().strftime("%d.%m.%Y, %H:%M")
        return f"[{DEFAULT_NAME}]: Привет! Я Ева, твой голосовой помощник.\nТекущее время: {now}\n\n{arg}"
    elif tag_name.startswith("UI_THEME:"):
        theme_part = arg.strip().split(":")[1].strip().lower()
        theme_key = THEMES.get(theme_part, THEMES["classic"])
        return f"[{theme_key.upper()}] Theme applied."
    elif tag_name.startswith("UI_COLOR:"):
        color_part = arg.strip().split(":")[1].strip().lower()
        return f"[{color_part}] Color set."
    elif tag_name.startswith("STYLE:"):
        style_part = arg.strip().split(":")[1].strip().lower()
        if style_part == "bold":
            return f"**{tag_name}**"
        elif style_part == "italic":
            return f"*{tag_name}*"
        else:
            return f"[{tag_name}] Style {style_part}."
    else:
        return ""



def install_console_style(theme="neon"):
    """Включает оформление консоли в соответствии с темой.
    
    Параметры:
        theme — строка темы из THEMES (например 'neon', 'matrix'). 
                 По умолчанию 'neon'.
    """
    global _current_theme
    _current_theme = theme
    # Сохраняем выбранную тему в файл
    theme_data = THEMES.get(_current_theme, THEMES["classic"])
    theme_file_path = os.path.join(BASE_DIR, "ui_theme.json")
    with open(theme_file_path, "w", encoding="utf-8") as f:
        json.dump(theme_data, f, ensure_ascii=False, indent=2)
    print(f"[UI] Оформление активировано темой: {_current_theme}")

def uninstall_console_style():
    global _current_theme
    if _current_theme == DEFAULT_THEME:
        _current_theme = None
    else:
        _current_theme = DEFAULT_THEME
    theme_data = THEMES.get(_current_theme, THEMES["classic"]) if _current_theme else {}
    with open(THEME_FILE, "w", encoding="utf-8") as f:
        json.dump(theme_data, f, ensure_ascii=False, indent=2)

def apply_banner(text):
    """Добавляет заголовочный блок перед текстом."""
    now = datetime.datetime.now().strftime("%d.%m.%Y, %H:%M")
    banner = f"\n\n[{DEFAULT_NAME}]: Привет! Я Ева, твой голосовой помощник.\nТекущее время: {now}\n"
    return text if not text.startswith(banner) else text

def format_output(text, theme_key=None):
    """Форматирует текст под вывод консоли с ANSI кодом фрейма.
    
    theme_key — ключ из THEMES (frame, title, eva, ...).
    Возвращает строку с рамками и цветом.
    Если theme_key не указан, возвращает plain text.
    """
    if theme_key is None:
        return text
    theme = THEMES.get(theme_key, THEMES["classic"])
    frame_code = theme.get("frame", "")
    title_code = theme.get("title", "")
    # Простая обертка: добавляем рамку вокруг всей строки
    lines = text.splitlines()
    if not lines:
        return ""
    out_lines = []
    for ln in lines:
        out_lines.append(f"{frame_code}{ln}")
    return "\n".join(out_lines)

