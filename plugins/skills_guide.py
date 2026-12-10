import ast
import os
import sys
import threading
import tkinter as tk
from tkinter import scrolledtext

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")

BG_COLOR = "#0F172A"
CARD_BG = "#1E293B"
INPUT_BG = "#0B1120"
TEXT_COLOR = "#F8FAFC"
ACCENT_BLUE = "#38BDF8"

SKILL_HELP = (
    "📖 СПРАВОЧНИК ВОЗМОЖНОСТЕЙ",
    [
        "• «Ева, что ты умеешь?» / «открой окно с возможностями» — открыть панель навыков.",
        "• «Ева, закрой окно возможностей» — закрыть панель навыков.",
    ],
)

PROMPT_MARKER_START = "### [SKILLS_GUIDE_RULES_START]"
PROMPT_MARKER_END = "### [SKILLS_GUIDE_RULES_END]"

PROMPT_RULES = f"""{PROMPT_MARKER_START}
СПРАВОЧНИК НАВЫКОВ И ОКНО ВОЗМОЖНОСТЕЙ:
- Если пользователь спрашивает о твоих возможностях, навыках, функциях или просит открыть/показать окно возможностей («что ты умеешь», «какие у тебя навыки», «открой окно с возможностями», «покажи команды», «инструкция») — ОБЯЗАТЕЛЬНО выведи тег [UI_SKILLS] и ответь вслух одним коротким предложением: «Открыла окно моих возможностей рядом с чатом». Никогда не говори, что не можешь открывать окна!
- Если пользователь просит закрыть окно возможностей или панель навыков — выведи тег [UI_SKILLS_CLOSE] и ответь: «Закрыла окно возможностей».
{PROMPT_MARKER_END}"""


def _ensure_prompt_rules():
    if not os.path.exists(PROMPT_FILE):
        return
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()

        cleaned_lines = [
            line
            for line in content.splitlines()
            if "[SHOW_SKILLS_WINDOW]" not in line
            and line.strip() not in ("ДОПОЛНИТЕЛЬНЫЙ НАВЫК:", "СПРАВОЧНИК НАВЫКОВ И КОМАНД:")
        ]
        cleaned = "\n".join(cleaned_lines)

        if PROMPT_MARKER_START in cleaned and PROMPT_MARKER_END in cleaned:
            before = cleaned.split(PROMPT_MARKER_START, 1)[0].rstrip()
            after = cleaned.split(PROMPT_MARKER_END, 1)[1].lstrip()
            new_content = f"{before}\n\n{PROMPT_RULES}\n\n{after}".strip() + "\n"
        else:
            new_content = cleaned.rstrip() + "\n\n" + PROMPT_RULES + "\n"

        if new_content != content:
            with open(PROMPT_FILE, "w", encoding="utf-8") as f:
                f.write(new_content)
    except Exception:
        pass


def _collect_active_sections() -> list[tuple[str, list[str]]]:
    installed = set()
    if os.path.isdir(PLUGINS_DIR):
        for fn in sorted(os.listdir(PLUGINS_DIR)):
            if fn.endswith(".py") and not fn.startswith("_"):
                installed.add(fn.lower())

    prompt_txt = ""
    if os.path.exists(PROMPT_FILE):
        try:
            with open(PROMPT_FILE, "r", encoding="utf-8") as f:
                prompt_txt = f.read()
        except Exception:
            pass

    sections = [
        (
            "💬 ОБЩЕНИЕ И ВВОД ТЕКСТА",
            [
                "• Голосом: позови по имени («Ева, ...») — после ответа 10 сек можно говорить без имени.",
                "• Текстом: пиши в поле внизу окна и жми Enter (Shift+Enter — новая строка).",
                "• «Ева, помолчи» / «тихо» — мгновенно прервать речь.",
                "• «Ева, очисти чат» — очистить ленту сообщений.",
                "• «Ева, проверь баланс» — обновить баланс открытого аккаунта.",
            ],
        )
    ]

    if any("memory_brain" in f for f in installed) or "[REMEMBER:" in prompt_txt:
        sections.append((
            "🧠 ПАМЯТЬ И ОБУЧЕНИЕ",
            [
                "• «Ева, запомни, что ...» — сохранить личный факт о тебе.",
                "• «Ева, забудь про ...» — удалить факт из памяти.",
                "• «Ева, запомни правило: когда я говорю Х, делай Y» — обучить новому сценарию.",
                "• «Ева, забудь правило про ...» — удалить усвоенный навык.",
            ],
        ))

    if any("voice_dictation" in f for f in installed) or "[DICTATION_START]" in prompt_txt:
        sections.append((
            "⌨️ ГОЛОСОВАЯ ПЕЧАТЬ В ОКНА WINDOWS",
            [
                "• «Ева, печать курсором» — обычный ввод текста в активное окно.",
                "• «Ева, печать в рифму» — перевод твоих слов в рифму в одну строку.",
                "• «Ева, печать стихами» — диктовка стихами столбиком.",
                "• «Стоп печать» — выход из режима диктовки обратно к Еве.",
            ],
        ))

    if any("fish_tts" in f for f in installed) or "[FISH_VOICE]" in prompt_txt:
        sections.append((
            "🎙️ ОЗВУЧКА И СМЕНА ГОЛОСА",
            [
                "• «Ева, смени голос» — пошаговая настройка ключа и выбор нового голоса из каталога.",
            ],
        ))

    if any("proxy_manager" in f for f in installed) or "[PROXY_" in prompt_txt:
        sections.append((
            "🌐 УПРАВЛЕНИЕ ПРОКСИ",
            [
                "• сочетание клавиш для быстрой вставки прокси из буфера обмена.",
                "• «Ева, проверь прокси» — тест скорости и выбор лучшего канала.",
                "• «Ева, переключи прокси» / «отключи прокси».",
            ],
        ))

    if any("reminders" in f for f in installed) or "[REMIND" in prompt_txt:
        sections.append((
            "⏰ НАПОМИНАНИЯ И ТАЙМЕРЫ",
            [
                "• «Ева, напомни через 15 минут ...» или «напомни в 18:30 ...».",
            ],
        ))

    if os.path.isdir(PLUGINS_DIR):
        for fn in sorted(os.listdir(PLUGINS_DIR)):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            fpath = os.path.join(PLUGINS_DIR, fn)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    tree = ast.parse(f.read(), filename=fpath)
                for node in tree.body:
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Name) and target.id == "SKILL_HELP":
                                val = ast.literal_eval(node.value)
                                if isinstance(val, tuple) and len(val) == 2 and isinstance(val[1], list):
                                    sections.append((str(val[0]), [str(x) for x in val[1]]))
            except Exception:
                pass

    return sections
_GUIDE_WIN = None


def _get_gui_module():
    for mod_name in ("00_ui_gui", "plugins.00_ui_gui", "ui_gui", "plugins.ui_gui"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            return mod
    return None


def _close_guide_window():
    global _GUIDE_WIN
    ui_mod = _get_gui_module()
    if ui_mod is not None:
        if hasattr(ui_mod, "execute_tag"):
            try:
                ui_mod.execute_tag("UI_SKILLS_CLOSE", "")
            except Exception:
                pass
        if hasattr(ui_mod, "_close_skills_panel"):
            try:
                ui_mod._close_skills_panel()
            except Exception:
                pass
    try:
        if _GUIDE_WIN is not None and _GUIDE_WIN.winfo_exists():
            _GUIDE_WIN.destroy()
    except Exception:
        pass
    _GUIDE_WIN = None


def _open_fallback_toplevel():
    global _GUIDE_WIN
    root = getattr(sys, "_eva_tk_root", None)
    if root is None:
        ui_mod = _get_gui_module()
        root = getattr(ui_mod, "root", None) if ui_mod else None
    if root is None:
        return

    def _build():
        global _GUIDE_WIN
        try:
            if _GUIDE_WIN is not None and _GUIDE_WIN.winfo_exists():
                _GUIDE_WIN.lift()
                _GUIDE_WIN.focus_force()
                return
        except Exception:
            pass

        win = tk.Toplevel(root)
        _GUIDE_WIN = win
        win.title("Ева — Справочник возможностей")
        win.configure(bg=BG_COLOR)
        win.attributes("-topmost", True)
        win.resizable(True, True)

        w, h = 500, 620
        try:
            root.update_idletasks()
            rx, ry = root.winfo_x(), root.winfo_y()
            rw = root.winfo_width()
            sw = win.winfo_screenwidth()
            x = rx + rw + 10 if (rx + rw + w + 20) <= sw else max(20, rx - w - 10)
            y = max(20, ry)
            win.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            win.geometry(f"{w}x{h}")

        header = tk.Frame(win, bg=CARD_BG, pady=10, padx=14)
        header.pack(fill=tk.X)

        tk.Label(
            header,
            text="📖 Что умеет Ева",
            bg=CARD_BG,
            fg=ACCENT_BLUE,
            font=("Segoe UI", 13, "bold"),
        ).pack(side=tk.LEFT)

        tk.Button(
            header,
            text="✕ Закрыть",
            bg="#EF4444",
            fg="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            command=win.destroy,
        ).pack(side=tk.RIGHT)

        text_box = scrolledtext.ScrolledText(
            win,
            bg=INPUT_BG,
            fg=TEXT_COLOR,
            font=("Segoe UI", 10),
            wrap=tk.WORD,
            relief=tk.FLAT,
            padx=14,
            pady=12,
            borderwidth=0,
        )
        text_box.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text_box.tag_config("section", foreground=ACCENT_BLUE, font=("Segoe UI", 11, "bold"))
        text_box.tag_config("item", foreground=TEXT_COLOR, font=("Segoe UI", 10))

        for title, items in _collect_active_sections():
            text_box.insert(tk.END, f"\n{title}\n", "section")
            for item in items:
                text_box.insert(tk.END, f"{item}\n", "item")

        text_box.config(state=tk.DISABLED)

    try:
        root.after(0, _build)
    except Exception:
        pass


def open_guide_window():
    ui_mod = _get_gui_module()
    if ui_mod is not None:
        if hasattr(ui_mod, "execute_tag"):
            try:
                res = ui_mod.execute_tag("UI_SKILLS", "")
                if res is not None:
                    return
            except Exception:
                pass
        if hasattr(ui_mod, "_open_skills_panel"):
            try:
                ui_mod._open_skills_panel()
                return
            except Exception:
                pass
    _open_fallback_toplevel()


def execute_tag(tag_name, arg=""):
    tag = (tag_name or "").strip().upper()
    if tag in ("UI_SKILLS", "SHOW_SKILLS_WINDOW"):
        open_guide_window()
        return ""
    if tag == "UI_SKILLS_CLOSE":
        _close_guide_window()
        return ""
    return None


def on_ready(core_api=None):
    threading.Thread(target=_ensure_prompt_rules, daemon=True).start()


_ensure_prompt_rules()
