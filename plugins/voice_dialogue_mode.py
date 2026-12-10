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
        "• «Поговори с Ваней / Алисой» — живой разговор голосом с другим помощником рядом.",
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

        if "VOICE_DIALOGUE_V3" in content:
            return

        skip_prefixes = (
            "ЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ",
            "- Если пользователь просит поговорить, поболтать",
            "- Вместо этого выведи в начале ответа тег",
            "- Определи точное имя собеседника",
            "- Никогда не отказывайся общаться",
            "- Пока идёт диалог, каждую свою реплику",
            "- Если собеседник попрощался или пользователь",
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
            "\n\nЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ: <!-- VOICE_DIALOGUE_V3 -->\n"
            "- Просьба «поговори с Алисой», «поговори с Ваней», «поболтай с Марусей», «спроси у Алисы» "
            "НЕ означает смену твоего собственного имени — НЕ используй [SET_NAME:] и НЕ говори «я не могу переключиться».\n"
            "- Также НЕ используй [TG_SEND] и не открывай мессенджеры, если пользователь не просил написать в Телеграм.\n"
            "- Это просьба обратиться вслух к другому голосовому помощнику, который стоит рядом в комнате. "
            "Выведи тег [VOICE_CHAT: <Имя_помощника>] и сразу поздоровайся с ним вслух, начав фразу с его имени "
            "(например: «Алиса, привет! Как дела?» или «Ваня, привет! О чём поговорим?»).\n"
            "- Пока идёт диалог с этим помощником, каждую свою реплику начинай с его имени и отвечай коротко (1–2 предложения).\n"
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
