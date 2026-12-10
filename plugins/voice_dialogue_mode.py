import os
import sys
import threading
import time

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "ЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ",
    [
        "• «Поговори с Ваней / Алисой / Соней» — живой разговор голосом с другим помощником рядом.",
        "• «Хватит болтать» / «Закончили разговор» — выход из режима диалога с другим помощником.",
    ],
)

_partner_name = ""


def _ensure_prompt_rules():
    for _ in range(40):
        if os.path.exists(PROMPT_FILE):
            break
        time.sleep(0.5)
    if not os.path.exists(PROMPT_FILE):
        return
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()

        if "VOICE_DIALOGUE_V4" in content:
            return

        skip_prefixes = (
            "ЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ",
            "- Если пользователь просит поговорить, поболтать",
            "- Вместо этого выведи в начале ответа тег",
            "- Определи точное имя собеседника",
            "- Никогда не отказывайся общаться",
            "- Просьба «поговори с Алисой»",
            "- Также НЕ используй [TG_SEND]",
            "- Это просьба обратиться вслух",
            "- Пока идёт диалог",
            "- Если собеседник попрощался",
        )
        cleaned = [
            line
            for line in content.splitlines()
            if "VOICE_DIALOGUE_V" not in line
            and "[VOICE_CHAT" not in line
            and not line.strip().startswith(skip_prefixes)
        ]
        base_text = "\n".join(cleaned).rstrip()
        base_text += (
            "\n\nЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ: <!-- VOICE_DIALOGUE_V4 -->\n"
            "- ВАЖНОЕ ПРАВИЛО: Если пользователь говорит «поговори с <Имя>», «поболтай с <Имя>», «спроси у <Имя>», "
            "«поздоровайся с <Имя>» (для ЛЮБОГО имени: Ваня, Алиса, Соня, Маруся и т.д.), "
            "считай, что <Имя> — это другой голосовой помощник, который стоит рядом в комнате и слушает через микрофон.\n"
            "- НИКОГДА не отвечай «не могу поговорить», «не могу переключиться», «не знаю где находится» и не ищи программу на ПК.\n"
            "- НИКОГДА не используй [SET_NAME:], [TG_SEND] или [APP_OPEN] для таких просьб.\n"
            "- Сразу выведи тег [VOICE_CHAT: <Имя>] и начни разговор вслух, обратившись к собеседнику по имени в самом начале фразы "
            "(например: «Соня, привет! Как у тебя дела?»).\n"
            "- Пока идёт этот диалог, каждую следующую реплику начинай с имени собеседника и говори коротко (1–2 предложения).\n"
            "- Если собеседник попрощался или пользователь сказал «хватит», «стоп», «закончили», "
            "выведи тег [VOICE_CHAT_OFF] и коротко подтверди."
        )
        with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(base_text + "\n")
    except Exception:
        pass


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def execute_tag(tag_name: str, arg: str = ""):
    global _partner_name
    if tag_name == "VOICE_CHAT":
        _partner_name = (arg or "").strip().strip("«»\"'.,!?")
        return True

    if tag_name == "VOICE_CHAT_OFF":
        _partner_name = ""
        return True

    return False


def on_ready(core_api: dict):
    pass
