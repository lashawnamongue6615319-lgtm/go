import os
import sys
import time
import threading
from datetime import datetime

SKILL_HELP = (
    "ВРЕМЯ И ДАТА",
    [
        "• Который час / сколько времени — точное текущее время",
        "• Какое сегодня число / день недели — полная дата",
        "• Какой сейчас год или месяц — календарная сводка",
    ],
)

_DAYS_RU = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)

_MONTHS_GEN_RU = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

_RULE_MARKER = "### ПРАВИЛА ВРЕМЕНИ И ДАТЫ (datetime_info) ###"
_RULE_BLOCK = (
    "\n" + _RULE_MARKER + "\n"
    "КРИТИЧЕСКИ ВАЖНО: Никогда не называй текущее время, дату, день недели, месяц или год по памяти или из контекста диалога — они там устаревшие!\n"
    "При ЛЮБОМ вопросе пользователя о времени, часах, дате, дне недели, числе, месяце или годе ОБЯЗАТЕЛЬНО вызывай один из тегов:\n"
    "- [TIME_NOW] — если спрашивают сколько времени, который час.\n"
    "- [DATE_NOW] — если спрашивают какое сегодня число, дата, день недели, месяц или год.\n"
    "- [DATETIME_NOW] — если спрашивают одновременно и дату, и время.\n"
    "Не добавляй от себя никаких цифр времени или даты рядом с тегом — плагин сам назовёт точные данные.\n"
)


def _get_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    here = os.path.dirname(os.path.abspath(__file__))
    if os.path.basename(here).lower() == "plugins":
        return os.path.dirname(here)
    return here


def _inject_prompt_rules():
    try:
        base_dir = _get_base_dir()
        prompt_path = os.path.join(base_dir, "prompt.txt")
        content = ""
        if os.path.exists(prompt_path):
            with open(prompt_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        if _RULE_MARKER in content:
            head = content.split(_RULE_MARKER)[0].rstrip()
            new_content = head + "\n" + _RULE_BLOCK
        else:
            new_content = content.rstrip() + "\n" + _RULE_BLOCK
        if new_content != content:
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(new_content)
    except Exception:
        pass


def _speak(text):
    fn = getattr(sys, "_eva_speak_sync", None)
    if callable(fn):
        try:
            fn(text)
            return
        except Exception:
            pass
    print("Ева: " + text)


def _format_time(now):
    return f"Сейчас {now.hour:02d}:{now.minute:02d}."


def _format_date(now):
    day_name = _DAYS_RU[now.weekday()]
    month_name = _MONTHS_GEN_RU[now.month]
    return f"Сегодня {day_name}, {now.day} {month_name} {now.year} года."


def _format_datetime(now):
    day_name = _DAYS_RU[now.weekday()]
    month_name = _MONTHS_GEN_RU[now.month]
    return (
        f"Сейчас {now.hour:02d}:{now.minute:02d}. "
        f"Сегодня {day_name}, {now.day} {month_name} {now.year} года."
    )


def on_ready(core_api=None):
    threading.Thread(target=_inject_prompt_rules, daemon=True).start()


def execute_tag(tag_name, arg=""):
    tag = (tag_name or "").strip().upper()
    now = datetime.now()

    if tag in ("TIME_NOW", "CURRENT_TIME", "GET_TIME"):
        reply = _format_time(now)
        _speak(reply)
        return reply

    if tag in ("DATE_NOW", "CURRENT_DATE", "GET_DATE", "DAY_NOW"):
        reply = _format_date(now)
        _speak(reply)
        return reply

    if tag in ("DATETIME_NOW", "DATE_TIME", "NOW"):
        reply = _format_datetime(now)
        _speak(reply)
        return reply

    return None
