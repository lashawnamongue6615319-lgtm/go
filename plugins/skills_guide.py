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


def _ensure_prompt_rules():
  if not os.path.exists(PROMPT_FILE):
    return
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if "[SHOW_SKILLS_WINDOW]" in content:
      return

    cleaned_lines = [
        line
        for line in content.splitlines()
        if "[SHOW_SKILLS_WINDOW]" not in line
        and line.strip() != "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:"
    ]
    base_text = "\n".join(cleaned_lines).rstrip()
    rules = (
        "\n\nСПРАВОЧНИК НАВЫКОВ И КОМАНД:\n"
        "- Если пользователь спрашивает о твоих возможностях, функциях или"
        " просит инструкцию («что ты умеешь», «какие у тебя навыки», «какие"
        " функции», «покажи команды», «помощь», «инструкция») — выведи тег"
        " [SHOW_SKILLS_WINDOW] и коротко ответь вслух: «Открыла список моих"
        " возможностей рядом с чатом».\n"
    )
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + rules)
  except Exception:
    pass


_ensure_prompt_rules()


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

  sections = []

  sections.append((
      "💬 ОБЩЕНИЕ И ВВОД ТЕКСТА",
      [
          "• Голосом: позови по имени («Ева, ...») — после ответа 10 сек можно"
          " говорить без имени.",
          "• Текстом: пиши в поле внизу окна и жми Enter (Shift+Enter — новая"
          " строка).",
          "• «Ева, помолчи» / «тихо» — мгновенно прервать речь.",
          "• «Ева, очисти чат» — очистить ленту сообщений.",
          "• «Ева, проверь баланс» — обновить баланс OpenRouter.",
      ],
  ))

  if (
      any("memory_brain" in f for f in installed)
      or "[REMEMBER:" in prompt_txt
  ):
    sections.append((
        "🧠 ПАМЯТЬ И ОБУЧЕНИЕ",
        [
            "• «Ева, запомни, что ...» — сохранить личный факт о тебе.",
            "• «Ева, забудь про ...» — удалить факт из памяти.",
            "• «Ева, запомни правило: когда я говорю Х, делай Y» — обучить"
            " новому сценарию.",
            "• «Ева, забудь правило про ...» — удалить усвоенный навык.",
        ],
    ))

  if (
      any("voice_dictation" in f for f in installed)
      or "[DICTATION_START]" in prompt_txt
  ):
    sections.append((
        "⌨️ ГОЛОСОВАЯ ПЕЧАТЬ В ОКНА WINDOWS",
        [
            "• «Ева, печать курсором» — обычный ввод текста в активное окно"
            " (поддерживает «точка», «запятая», «новая строка», «отмена»).",
            "• «Ева, печать в рифму» — перевод твоих слов в рифму в одну"
            " строку.",
            "• «Ева, печать стихами» — диктовка стихами столбиком.",
            "• «Стоп печать» — выход из режима диктовки обратно к Еве.",
        ],
    ))

  if (
      any("fish_tts" in f for f in installed)
      or "[FISH_VOICE]" in prompt_txt
  ):
    sections.append((
        "🎙️ ОЗВУЧКА И СМЕНА ГОЛОСА (FISH AUDIO)",
        [
            "• «Ева, как сменить голос» / «смени голос» — пошаговая настройка"
            " API-ключа и выбор нового голоса из каталога.",
            "• «Ева, верни голос Силеро» — переключиться на локальный голос.",
            "• «Ева, включи нейросетевой голос» — вернуть голос Fish Audio.",
        ],
    ))

  if (
      any("voice_recorder" in f for f in installed)
      or "[SAVE_VOICE_MP3:" in prompt_txt
  ):
    sections.append((
        "🎵 ЗАПИСЬ ГОЛОСА В MP3",
        [
            "• «Ева, озвучь и сохрани в mp3: [твой текст]» — запишет текст"
            " голосом Евы и сохранит MP3-файл на Рабочий стол.",
        ],
    ))

  if (
      any("name_changer" in f for f in installed)
      or "[RENAME:" in prompt_txt
  ):
    sections.append((
        "🏷️ СМЕНА ИМЕНИ АССИСТЕНТА",
        [
            "• «Ева, смени имя на Дима» (или любое другое) — изменит имя"
            " пробуждения и род ответов.",
        ],
    ))

  if (
      any("plugin_installer" in f for f in installed)
      or "[INSTALL_PLUGIN]" in prompt_txt
  ):
    sections.append((
        "🧩 УСТАНОВКА НОВЫХ МОДУЛЕЙ",
        [
            "• Выдели скачанный .py файл в Проводнике (Ctrl+C) и скажи: «Ева,"
            " установи модуль из буфера».",
        ],
    ))

  if any("proxy_manager" in f for f in installed) or "[PROXY_" in prompt_txt:
    sections.append((
        "🌐 УПРАВЛЕНИЕ ПРОКСИ",
        [
            "• Ctrl+Alt+P — быстрая вставка прокси из буфера обмена.",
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
                if (
                    isinstance(val, tuple)
                    and len(val) == 2
                    and isinstance(val[1], list)
                ):
                  sections.append((str(val[0]), [str(x) for x in val[1]]))
      except Exception:
        pass

  return sections
_help_window = None


def _calc_side_geometry(parent_root, width=440) -> str:
  """Ставит окно строго вровень по высоте с главным окном чата."""
  try:
    parent_root.update_idletasks()
    px = parent_root.winfo_x()
    py = parent_root.winfo_y()
    pw = parent_root.winfo_width()
    ph = parent_root.winfo_height()
    screen_w = parent_root.winfo_screenwidth()

    gap = 10
    if px + pw + gap + width <= screen_w:
      x = px + pw + gap
    elif px - gap - width >= 0:
      x = px - gap - width
    else:
      x = max(10, screen_w - width - 20)
    return f"{width}x{ph}+{x}+{py}"
  except Exception:
    return f"{width}x620+640+120"


def _render_help_in_parent(parent_root):
  global _help_window
  if _help_window is not None:
    try:
      if _help_window.winfo_exists():
        _help_window.geometry(_calc_side_geometry(parent_root))
        _help_window.lift()
        _help_window.focus_force()
        return
    except Exception:
      pass

  win = tk.Toplevel(parent_root)
  _help_window = win
  win.title("✨ Навыки и команды Евы")
  win.configure(bg=BG_COLOR)
  win.geometry(_calc_side_geometry(parent_root))
  win.minsize(380, 440)

  body = tk.Frame(win, bg=CARD_BG, padx=8, pady=8)
  body.pack(fill="both", expand=True, padx=12, pady=12)

  box = scrolledtext.ScrolledText(
      body,
      wrap=tk.WORD,
      bg=INPUT_BG,
      fg=TEXT_COLOR,
      selectbackground="#2563EB",
      selectforeground="white",
      font=("Segoe UI", 10),
      relief="flat",
      padx=10,
      pady=10,
  )
  box.pack(fill="both", expand=True)

  box.tag_config(
      "sec_title",
      foreground=ACCENT_BLUE,
      font=("Segoe UI", 10, "bold"),
      spacing1=8,
      spacing3=4,
  )
  box.tag_config(
      "item",
      foreground="#E2E8F0",
      font=("Segoe UI", 9),
      lmargin1=8,
      lmargin2=18,
      spacing3=3,
  )

  for title, items in _collect_active_sections():
    box.insert(tk.END, f"{title}\n", "sec_title")
    for item in items:
      box.insert(tk.END, f"{item}\n", "item")

  box.config(state="disabled")

  def _copy_selection(event=None):
    try:
      sel = box.get(tk.SEL_FIRST, tk.SEL_LAST)
      if sel:
        win.clipboard_clear()
        win.clipboard_append(sel)
        win.update()
    except tk.TclError:
      pass
    return "break"

  def _select_all(event=None):
    box.tag_add(tk.SEL, "1.0", "end-1c")
    return "break"

  def _on_ctrl(event):
    if event.keycode == 67:  # C на любой раскладке
      return _copy_selection()
    if event.keycode == 65:  # A на любой раскладке
      return _select_all()
    return None

  box.bind("<Control-c>", _copy_selection)
  box.bind("<Control-C>", _copy_selection)
  box.bind("<Control-KeyPress>", _on_ctrl)

  ctx = tk.Menu(
      win,
      tearoff=0,
      bg=CARD_BG,
      fg=TEXT_COLOR,
      activebackground="#2563EB",
      activeforeground="white",
  )
  ctx.add_command(label="📋 Копировать", command=_copy_selection)
  ctx.add_command(label="Выделить всё", command=_select_all)
  box.bind("<Button-3>", lambda e: ctx.tk_popup(e.x_root, e.y_root))


def _open_skills_window():
  ui_mod = sys.modules.get("ui_gui") or sys.modules.get("plugins.ui_gui")
  gui_inst = getattr(ui_mod, "_gui_instance", None) if ui_mod else None
  if gui_inst and getattr(gui_inst, "root", None):
    gui_inst.root.after(0, lambda: _render_help_in_parent(gui_inst.root))
    return

  def _standalone():
    root = tk.Tk()
    root.withdraw()
    _render_help_in_parent(root)
    if _help_window:
      _help_window.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()

  threading.Thread(target=_standalone, daemon=True).start()


def execute_tag(tag_name: str, arg: str = ""):
  if tag_name == "SHOW_SKILLS_WINDOW":
    _open_skills_window()
    return True
  return False
