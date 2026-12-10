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
    "ЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ",
    [
        "• «Поговори с Ваней / Алисой» — живой разговор голосом с другим помощником рядом.",
        "• «Хватит болтать» / «Закончили разговор» — выход из режима диалога с другим помощником.",
    ],
)

_partner_name = ""
_last_turn_ts = 0.0
_DIALOGUE_TTL = 35.0
_wrapped_speak = False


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

        if "VOICE_DIALOGUE_V2" in content:
            return

        cleaned = [
            line
            for line in content.splitlines()
            if "VOICE_DIALOGUE_V" not in line
            and "[VOICE_CHAT" not in line
            and "ЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ" not in line
            and "Если пользователь просит поговорить, поболтать" not in line
            and "Вместо этого выведи в начале ответа тег" not in line
            and "Пока идёт диалог, каждую свою реплику" not in line
            and "Если собеседник попрощался или пользователь" not in line
        ]
        base_text = "\n".join(cleaned).rstrip()
        base_text += (
            "\n\nЖИВОЙ ГОЛОСОВОЙ ДИАЛОГ С ДРУГИМ ПОМОЩНИКОМ: <!-- VOICE_DIALOGUE_V2 -->\n"
            "- Если пользователь просит поговорить, поболтать, поздороваться или что-то спросить вслух "
            "у любого другого голосового помощника рядом (например, с Алисой, Ваней, Марусей и т.д.) "
            "и НЕ просит отправить сообщение в Телеграм, НИКОГДА не используй [TG_SEND] и не открывай мессенджеры.\n"
            "- Определи точное имя собеседника из фразы пользователя, выведи в начале ответа тег "
            "[VOICE_CHAT: <Имя_собеседника>] и сразу начни живую реплику с этого имени "
            "(например, если попросили поговорить с Алисой — пиши «Алиса, привет! Как дела?»).\n"
            "- Никогда не отказывайся общаться с другим голосовым помощником — просто поздоровайся с ним по имени.\n"
            "- Пока идёт диалог, каждую свою реплику начинай с имени текущего собеседника и отвечай коротко (1–2 предложения).\n"
            "- Если собеседник попрощался или пользователь сказал «хватит», «стоп», «закончили», "
            "выведи тег [VOICE_CHAT_OFF] и коротко подтверди."
        )
        with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(base_text + "\n")
    except Exception:
        pass


threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


def _format_dialogue_utterance(text: str) -> str:
    global _partner_name, _last_turn_ts
    if not _partner_name:
        return text
    if time.time() - _last_turn_ts > _DIALOGUE_TTL:
        _partner_name = ""
        return text

    clean = text.strip()
    if not clean:
        return text

    _last_turn_ts = time.time()
    pattern = rf"^{re.escape(_partner_name)}[\s,!.:—-]"
    if not re.match(pattern, clean, flags=re.IGNORECASE):
        return f"{_partner_name}, {clean[0].lower() + clean[1:] if len(clean) > 1 else clean}"
    return clean


def _install_speak_wrapper():
    global _wrapped_speak
    if _wrapped_speak:
        return
    orig_sync = getattr(sys, "_eva_speak_sync", None)
    if callable(orig_sync):
        def wrapped_sync(clean_text: str):
            orig_sync(_format_dialogue_utterance(clean_text))

        sys._eva_speak_sync = wrapped_sync
        _wrapped_speak = True

    main_mod = sys.modules.get("__main__")
    if main_mod and hasattr(main_mod, "speak_sync"):
        orig_main_sync = main_mod.speak_sync
        if callable(orig_main_sync) and getattr(orig_main_sync, "__name__", "") != "wrapped_main_sync":
            def wrapped_main_sync(clean_text: str):
                orig_main_sync(_format_dialogue_utterance(clean_text))

            main_mod.speak_sync = wrapped_main_sync


def execute_tag(tag_name: str, arg: str = ""):
    global _partner_name, _last_turn_ts
    if tag_name == "VOICE_CHAT":
        name = (arg or "").strip().strip("«»\"'.,!?")
        if name:
            _partner_name = name
            _last_turn_ts = time.time()
        return True

    if tag_name == "VOICE_CHAT_OFF":
        _partner_name = ""
        _last_turn_ts = 0.0
        return True

    return False


def on_ready(core_api: dict):
    _install_speak_wrapper()


threading.Thread(
    target=lambda: (time.sleep(0.6), _install_speak_wrapper()), daemon=True
).start()
