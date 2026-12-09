import datetime
import json
import os
import re
import sys
import threading
import time

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REMINDERS_FILE = os.path.join(BASE_DIR, "reminders.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "⏰ НАПОМИНАНИЯ",
    [
        "• «Напомни через 15 минут выключить плиту»",
        "• «Напомни в 18:30 позвонить врачу»",
        "• «Напомни 25 ноября в 14:00 сдать отчёт»",
        "• «Какие у меня напоминания?» / «Удали напоминание про врача»",
    ],
)

MONTHS_RU = (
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

PLUGIN_PROMPT_BLOCK = (
    "\n\nНАПОМИНАНИЯ И ЗАДАЧИ: <!-- REMIND_V2 -->\n"
    "- Если пользователь просит напомнить ЧЕРЕЗ какое-то время («через 2"
    " минуты», «через полчаса», «через полтора часа», «через 3 часа») —"
    " переведи это время в общее количество МИНУТ (например, полчаса = 30, 2"
    " часа = 120) и выведи тег [REMIND_IN: число_минут | текст напоминания] и"
    " коротко подтверди.\n"
    "- Если пользователь просит напомнить в конкретное ВРЕМЯ сегодня или"
    " завтра без указания числа месяца («в 18:30», «в 9 утра», «завтра в"
    " 15:00») — выведи тег [REMIND_AT: ЧЧ:ММ | текст напоминания] (или"
    " [REMIND_AT: завтра ЧЧ:ММ | текст]) и коротко подтверди.\n"
    "- Если указана точная дата и месяц («25 ноября в 14:00») — выведи тег"
    " [REMIND: ГГГГ-ММ-ДД ЧЧ:ММ | текст напоминания] и коротко подтверди.\n"
    "- Если пользователь спрашивает, какие у него есть напоминания, планы или"
    " задачи («какие напоминания», «продиктуй напоминания», «список"
    " напоминаний») — выведи СТРОГО ТОЛЬКО тег [REMIND_LIST] без единого"
    " слова от себя!\n"
    "- Если пользователь просит удалить конкретное напоминание («удали"
    " напоминание про врача») — выведи тег [REMIND_DEL: ключевое слово] и"
    " подтверди.\n"
    "- Если пользователь просит удалить все напоминания («очисти все"
    " напоминания», «удали все задачи») — выведи тег [REMIND_CLEAR] и"
    " подтверди.\n"
)


def _inject_prompt_rules() -> bool:
    if not os.path.exists(PROMPT_FILE):
        return False
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()

        if "REMIND_V2" in content:
            return True

        cleaned_lines = []
        skip_block = False
        for line in content.splitlines():
            if line.strip().startswith("НАПОМИНАНИЯ И ЗАДАЧИ:"):
                skip_block = True
                continue
            if skip_block and line.startswith("- "):
                continue
            skip_block = False
            if any(
                t in line
                for t in (
                    "[REMIND:",
                    "[REMIND_IN:",
                    "[REMIND_AT:",
                    "[REMIND_LIST]",
                    "[REMIND_DEL:",
                    "[REMIND_CLEAR]",
                )
            ):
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
    print(f"⏰ {text}", flush=True)
    main_mod = sys.modules.get("__main__")
    speak_fn = getattr(main_mod, "speak_sync", None) if main_mod else None
    if callable(speak_fn):
        try:
            speak_fn(text)
        except Exception:
            pass
def _load_reminders() -> list:
    if os.path.exists(REMINDERS_FILE):
        try:
            with open(REMINDERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            pass
    return []


def _save_reminders(items: list):
    try:
        with open(REMINDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[Ошибка сохранения напоминаний]: {e}", flush=True)


def _format_dt_human(dt: datetime.datetime) -> str:
    today = datetime.date.today()
    tomorrow = today + datetime.timedelta(days=1)
    time_part = dt.strftime("%H:%M")

    if dt.date() == today:
        return f"сегодня в {time_part}"
    if dt.date() == tomorrow:
        return f"завтра в {time_part}"
    return f"{dt.day} {MONTHS_RU[dt.month]} в {time_part}"


def get_startup_briefing() -> str:
    # Пустая строка, чтобы ядро/нейросеть не дублировали сводку в диалоге
    return ""


def _build_startup_briefing() -> str:
    items = _load_reminders()
    if not items:
        return ""

    today = datetime.date.today()
    tomorrow = today + datetime.timedelta(days=1)
    upcoming = []

    for item in items:
        try:
            dt = datetime.datetime.strptime(item["time"], "%Y-%m-%d %H:%M")
            if dt.date() in (today, tomorrow):
                upcoming.append((dt, item["text"]))
        except Exception:
            continue

    if not upcoming:
        return ""

    upcoming.sort(key=lambda x: x[0])
    phrases = [f"{_format_dt_human(dt)} — {text}" for dt, text in upcoming]
    return "Кстати, напоминаю о планах: " + "; ".join(phrases) + "."


def get_all_reminders_speech() -> str:
    items = _load_reminders()
    if not items:
        return "У тебя сейчас нет активных напоминаний."

    parsed = []
    for item in items:
        try:
            dt = datetime.datetime.strptime(item["time"], "%Y-%m-%d %H:%M")
            parsed.append((dt, item["text"]))
        except Exception:
            continue

    if not parsed:
        return "У тебя сейчас нет активных напоминаний."

    parsed.sort(key=lambda x: x[0])
    phrases = [f"{_format_dt_human(dt)} — {text}" for dt, text in parsed]
    return "Вот твои активные напоминания: " + "; ".join(phrases) + "."


def check_due_reminders() -> list:
    items = _load_reminders()
    if not items:
        return []

    now = datetime.datetime.now()
    due_texts = []
    remaining_items = []

    for item in items:
        try:
            target_dt = datetime.datetime.strptime(item["time"], "%Y-%m-%d %H:%M")
            if now >= target_dt:
                due_texts.append(item["text"])
            else:
                remaining_items.append(item)
        except Exception:
            continue

    if due_texts:
        _save_reminders(remaining_items)

    return due_texts


def _reminder_daemon():
    # Ждём 8 секунд при старте, чтобы Ева успела сказать приветствие
    time.sleep(40.0)
    if os.environ.get("EVA_BRIEFING_DONE") != "1":
        os.environ["EVA_BRIEFING_DONE"] = "1"
        briefing = _build_startup_briefing()
        if briefing:
            _speak(briefing)

    while True:
        try:
            due = check_due_reminders()
            for task_text in due:
                _speak(f"Напоминаю! {task_text}")
        except Exception as e:
            print(f"[Ошибка фоновой проверки напоминаний]: {e}", flush=True)
        time.sleep(5.0)


def _save_new_task(target_dt: datetime.datetime, task_text: str):
    dt_str = target_dt.strftime("%Y-%m-%d %H:%M")
    items = _load_reminders()
    items.append({"time": dt_str, "text": task_text})
    _save_reminders(items)
    print(f"⏰ Напоминание сохранено: {dt_str} -> {task_text}", flush=True)


def execute_tag(tag_name: str, arg: str = "") -> bool:
    now = datetime.datetime.now()

    if tag_name == "REMIND_IN":
        parts = arg.split("|", 1)
        if len(parts) != 2:
            return True
        mins_match = re.search(r"(\d+(?:[.,]\d+)?)", parts[0])
        task_text = parts[1].strip()
        if not mins_match or not task_text:
            return True
        minutes = float(mins_match.group(1).replace(",", "."))
        _save_new_task(now + datetime.timedelta(minutes=minutes), task_text)
        return True

    if tag_name == "REMIND_AT":
        parts = arg.split("|", 1)
        if len(parts) != 2:
            return True
        time_part = parts[0].strip().lower()
        task_text = parts[1].strip()
        m = re.search(r"(\d{1,2})[:.](\d{2})", time_part)
        if not m or not task_text:
            return True
        hh, mm = int(m.group(1)), int(m.group(2))
        target_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if "завтра" in time_part or target_dt <= now:
            target_dt += datetime.timedelta(days=1)
        _save_new_task(target_dt, task_text)
        return True

    if tag_name == "REMIND":
        parts = arg.split("|", 1)
        if len(parts) != 2:
            return True
        dt_str, task_text = parts[0].strip(), parts[1].strip()
        try:
            target_dt = datetime.datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
            _save_new_task(target_dt, task_text)
        except Exception:
            pass
        return True

    if tag_name == "REMIND_LIST":
        _speak(get_all_reminders_speech())
        return True

    if tag_name == "REMIND_DEL":
        kw = arg.strip().lower()
        if kw:
            items = _load_reminders()
            new_items = [i for i in items if kw not in i.get("text", "").lower()]
            _save_reminders(new_items)
        return True

    if tag_name == "REMIND_CLEAR":
        _save_reminders([])
        return True

    return False


if os.environ.get("EVA_REMINDERS_STARTED") != "1":
    os.environ["EVA_REMINDERS_STARTED"] = "1"
    threading.Thread(target=_ensure_prompt_rules_worker, daemon=True).start()
    threading.Thread(target=_reminder_daemon, daemon=True).start()
