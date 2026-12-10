import ctypes
from datetime import datetime
import importlib.util
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import scrolledtext
import requests
import speech_recognition as sr


class _MutedSystemTTS:

  def init(self, *a, **kw):
    return self

  def say(self, *a, **kw):
    pass

  def runAndWait(self, *a, **kw):
    pass

  def setProperty(self, *a, **kw):
    pass

  def getProperty(self, *a, **kw):
    return []

  def stop(self, *a, **kw):
    pass


sys.modules["pyttsx3"] = _MutedSystemTTS()

if getattr(sys, "frozen", False):
  BASE_DIR = os.path.dirname(sys.executable)
else:
  BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")
API_KEY_FILE = os.path.join(BASE_DIR, "API_KEY.txt")
PROXY_FILE = os.path.join(BASE_DIR, "PROXY.txt")
GUI_POS_FILE = os.path.join(BASE_DIR, "gui_window_pos.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")

SKILL_HELP = (
    "💬 ОКНО И СИСТЕМА",
    [
        "• «Что ты умеешь?» — открыть или обновить это окно навыков",
        "• «Очисти чат» — удалить всю переписку из окна",
        "• «Проверь баланс» — обновить и озвучить остаток OpenRouter",
    ],
)

BG_COLOR = "#0F172A"
CARD_BG = "#1E293B"
INPUT_BG = "#0B1120"
TEXT_COLOR = "#F8FAFC"
MUTED_TEXT = "#9FB3D1"
ACCENT_BLUE = "#2563EB"

FONT_MAIN = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI", 10, "bold")
FONT_TITLE = ("Segoe UI", 13, "bold")

_GUI_STARTED = False
_gui_instance = None
_active_proxy_cache = ""
_typed_input_queue = queue.Queue()
_chat_history_lock = threading.Lock()


def _ensure_prompt_rules():
  if not os.path.exists(PROMPT_FILE):
    return False
  try:
    with open(PROMPT_FILE, "r", encoding="utf-8") as f:
      content = f.read()

    if "[UI_SKILLS_CLOSE]" in content:
      return True

    cleaned_lines = [
        line
        for line in content.splitlines()
        if "[UI_CLEAR]" not in line
        and "[UI_BALANCE]" not in line
        and "[UI_SKILLS]" not in line
        and "[UI_SKILLS_CLOSE]" not in line
        and line.strip() != "ДОПОЛНИТЕЛЬНЫЙ НАВЫК:"
        and line.strip() != "УПРАВЛЕНИЕ ОКНОМ ЧАТА:"
    ]
    base_text = "\n".join(cleaned_lines).rstrip()
    rules = (
        "\n\nУПРАВЛЕНИЕ ОКНОМ ЧАТА:\n"
        "- Показать список всех твоих навыков и возможностей («что ты"
        " умеешь», «покажи навыки», «список команд», «помощь»): выведи"
        " ТОЛЬКО тег [UI_SKILLS].\n"
        "- Закрыть окно навыков («закрой навыки», «скрой справку», «убери"
        " список команд»): выведи ТОЛЬКО тег [UI_SKILLS_CLOSE].\n"
        "- Очистить окно чата по просьбе пользователя («очисти чат», «удали"
        " переписку», «очисти экран»): выведи ТОЛЬКО тег [UI_CLEAR].\n"
        "- Обновить и показать баланс OpenRouter («проверь баланс», «обнови"
        " баланс», «сколько денег на балансе»): выведи ТОЛЬКО тег"
        " [UI_BALANCE].\n"
    )
    with open(PROMPT_FILE, "w", encoding="utf-8") as f:
      f.write(base_text + rules)
    return True
  except Exception:
    return False


def _prompt_rules_worker():
  for _ in range(180):
    if _ensure_prompt_rules():
      return
    time.sleep(2.0)


threading.Thread(target=_prompt_rules_worker, daemon=True).start()


def _get_current_wake_name() -> str:
  if os.path.exists(BRAIN_FILE):
    try:
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
      saved = data.get("settings", {}).get("ASSISTANT_NAME", "").strip()
      if saved:
        return saved
    except Exception:
      pass
  env_name = os.environ.get("EVA_ASSISTANT_NAME", "").strip()
  if env_name:
    return env_name
  return "Ева"

_orig_ui_listen = sr.Recognizer.listen
_orig_ui_recognize = sr.Recognizer.recognize_google


class _TypedAudioSentinel:

  def __init__(self, text: str):
    self.text = text


def _ui_hooked_listen(self, source, timeout=None, phrase_time_limit=None):
  if not getattr(self, "_is_onboarding_listener", False):
    while getattr(sys, "_eva_onboarding_active", False):
      time.sleep(0.5)

  if not _typed_input_queue.empty():
    try:
      txt = _typed_input_queue.get_nowait()
      return _TypedAudioSentinel(txt)
    except queue.Empty:
      pass

  effective_timeout = min(float(timeout), 10.0) if timeout is not None else None
  deadline = (
      (time.time() + effective_timeout)
      if effective_timeout is not None
      else None
  )

  while True:
    if getattr(sys, "_eva_onboarding_active", False) and not getattr(
        self, "_is_onboarding_listener", False
    ):
      time.sleep(0.3)
      raise sr.WaitTimeoutError("onboarding active")

    if not _typed_input_queue.empty():
      try:
        txt = _typed_input_queue.get_nowait()
        return _TypedAudioSentinel(txt)
      except queue.Empty:
        pass

    if deadline is not None:
      rem = deadline - time.time()
      if rem <= 0:
        raise sr.WaitTimeoutError("listening timed out")
      step = min(0.8, rem)
    else:
      step = 0.8

    try:
      return _orig_ui_listen(
          self, source, timeout=step, phrase_time_limit=phrase_time_limit
      )
    except sr.WaitTimeoutError:
      continue


def _ui_hooked_recognize(
    self, audio_data, key=None, language="ru-RU", **kwargs
):
  if isinstance(audio_data, _TypedAudioSentinel):
    wake = _get_current_wake_name()
    txt = audio_data.text.strip()
    if not txt.lower().startswith(wake.lower()):
      return f"{wake} {txt}"
    return txt
  return _orig_ui_recognize(
      self, audio_data, key=key, language=language, **kwargs
  )


sr.Recognizer.listen = _ui_hooked_listen
sr.Recognizer.recognize_google = _ui_hooked_recognize


def _hide_console():
  try:
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if hwnd:
      ctypes.windll.user32.ShowWindow(hwnd, 0)
  except Exception:
    pass


def _read_api_key() -> str:
  if not os.path.exists(API_KEY_FILE):
    return ""
  try:
    with open(API_KEY_FILE, "r", encoding="utf-8") as f:
      for line in f:
        s = line.strip()
        if s and not s.startswith("#"):
          return s
  except Exception:
    pass
  return ""


def _get_proxy_candidates() -> list:
  candidates = []
  for val in (_active_proxy_cache, os.environ.get("EVA_ACTIVE_PROXY", "")):
    if val and val.lower() != "direct" and val not in candidates:
      candidates.append(val)
  if os.path.exists(PROXY_FILE):
    try:
      with open(PROXY_FILE, "r", encoding="utf-8") as f:
        for line in f:
          p = line.strip()
          if (
              p
              and not p.startswith("#")
              and p.lower() != "direct"
              and p not in candidates
          ):
            candidates.append(p)
    except Exception:
      pass
  return candidates


def _get_openrouter_balance():
  api_key = _read_api_key()
  if not api_key:
    return None

  headers = {"Authorization": f"Bearer {api_key}"}
  url = "https://openrouter.ai" + "/api/v1/credits"
  proxies_to_try = _get_proxy_candidates() + [None]

  for proxy in proxies_to_try:
    try:
      import httpx

      with httpx.Client(proxy=proxy, timeout=8.0) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 200:
          data = resp.json().get("data", {})
          return round(
              float(data["total_credits"]) - float(data["total_usage"]), 4
          )
    except Exception:
      pass
    try:
      px_dict = {"http": proxy, "https": proxy} if proxy else None
      resp = requests.get(url, headers=headers, proxies=px_dict, timeout=8)
      if resp.status_code == 200:
        data = resp.json().get("data", {})
        return round(
            float(data["total_credits"]) - float(data["total_usage"]), 4
        )
    except Exception:
      pass

  return None


def _load_ui_chat_history() -> list:
  with _chat_history_lock:
    if not os.path.exists(BRAIN_FILE):
      return []
    try:
      with open(BRAIN_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
      hist = data.get("ui_chat_history", [])
      return hist if isinstance(hist, list) else []
    except Exception:
      return []


def _save_ui_chat_history(entries: list):
  with _chat_history_lock:
    data = {}
    if os.path.exists(BRAIN_FILE):
      try:
        with open(BRAIN_FILE, "r", encoding="utf-8") as f:
          loaded = json.load(f)
        if isinstance(loaded, dict):
          data = loaded
      except Exception:
        pass
    data["ui_chat_history"] = entries[-150:]
    tmp_path = BRAIN_FILE + ".tmp"
    try:
      with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
      os.replace(tmp_path, BRAIN_FILE)
    except Exception:
      try:
        if os.path.exists(tmp_path):
          os.remove(tmp_path)
      except Exception:
        pass


def _collect_all_skills() -> list:
  sections = [(
      "💬 ОКНО И СИСТЕМА",
      [
          "• «Что ты умеешь?» — открыть или обновить это окно навыков",
          "• «Очисти чат» — удалить всю переписку из окна",
          "• «Проверь баланс» — обновить и озвучить остаток OpenRouter",
          "• «Запомни ...» / «Забудь ...» — долговременная память",
          "• «Обучись: ...» — добавить новое правило поведения",
          "• «Диктуй ...» / «Напиши пароль ...» — голосовой ввод под курсор",
          "• «Напомни через 10 минут ...» — таймеры и напоминания",
          "• «Включи автозапуск» — запуск при старте Windows",
          "• Ctrl + Alt + P — добавить прокси из буфера обмена",
      ],
  )]

  if not os.path.isdir(PLUGINS_DIR):
    return sections

  seen_titles = {sections[0][0]}
  for fname in sorted(os.listdir(PLUGINS_DIR)):
    if not fname.endswith(".py") or fname.startswith("_") or fname == "00_ui_gui.py":
      continue
    fpath = os.path.join(PLUGINS_DIR, fname)
    try:
      with open(fpath, "r", encoding="utf-8") as f:
        src = f.read()
      if "SKILL_HELP" not in src:
        continue
      mod_name = f"_skill_scan_{fname[:-3]}"
      spec = importlib.util.spec_from_file_location(mod_name, fpath)
      if spec and spec.loader:
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sh = getattr(mod, "SKILL_HELP", None)
        if isinstance(sh, (tuple, list)) and len(sh) == 2:
          title, items = str(sh[0]), list(sh[1])
          if title not in seen_titles and items:
            seen_titles.add(title)
            sections.append((title, items))
    except Exception:
      pass

  return sections


class _StdoutRedirector:

  def __init__(self, orig_stdout, app):
    self.orig = orig_stdout
    self.app = app
    self._buf = ""

  def write(self, text):
    if self.orig:
      try:
        self.orig.write(text)
      except Exception:
        pass
    self._buf += text
    while "\n" in self._buf:
      line, self._buf = self._buf.split("\n", 1)
      clean_line = line.strip()
      if clean_line:
        self.app.enqueue_log(clean_line)

  def flush(self):
    if self.orig:
      try:
        self.orig.flush()
      except Exception:
        pass
class EvaGUI:

  def __init__(self):
    self.root = tk.Tk()
    self._assistant_name = _get_current_wake_name()
    self.root.title(f"{self._assistant_name} — Голосовой помощник")
    self.root.configure(bg=BG_COLOR)
    self.root.geometry("460x620")
    self.root.minsize(400, 500)

    self._active_deadline = 0.0
    self._skills_win = None
    self._chat_history = _load_ui_chat_history()
    self._last_log_text = ""
    self._last_log_time = 0.0
    self._restore_geometry()
    self._build_ui()
    self._restore_chat_history()

    self.root.protocol("WM_DELETE_WINDOW", self._on_close)
    self.refresh_balance_async()
    self._tick_timer()
    self._watch_mic_status()

  def _restore_geometry(self):
    try:
      if os.path.exists(GUI_POS_FILE):
        with open(GUI_POS_FILE, "r", encoding="utf-8") as f:
          geo = json.load(f).get("geometry")
          if geo:
            self.root.geometry(geo)
    except Exception:
      pass

  def _restore_chat_history(self):
    if not self._chat_history:
      return
    self.log_box.config(state="normal")
    for item in self._chat_history:
      if isinstance(item, dict):
        ts = str(item.get("ts", ""))
        text = str(item.get("text", ""))
        tag = str(item.get("tag", "sys"))
        if tag not in ("user", "eva", "sys", "orange"):
          tag = "sys"
        if text:
          prefix = f"[{ts}] " if ts else ""
          self.log_box.insert(tk.END, f"{prefix}{text}\n", tag)
    self.log_box.see(tk.END)
    self.log_box.config(state="disabled")

  def _section(self):
    frame = tk.Frame(self.root, bg=CARD_BG, padx=12, pady=10)
    frame.pack(fill="x", padx=14, pady=6)
    return frame

  def _build_ui(self):
    header = self._section()
    top_row = tk.Frame(header, bg=CARD_BG)
    top_row.pack(fill="x")

    self.title_label = tk.Label(
        top_row,
        text=f"✨ {self._assistant_name}",
        bg=CARD_BG,
        fg=TEXT_COLOR,
        font=FONT_TITLE,
    )
    self.title_label.pack(side="left")

    self.balance_label = tk.Label(
        top_row,
        text="Баланс: загрузка...",
        bg=CARD_BG,
        fg="#7EE787",
        font=FONT_BOLD,
    )
    self.balance_label.pack(side="right")

    status_row = tk.Frame(header, bg=CARD_BG)
    status_row.pack(fill="x", pady=(6, 0))

    self.status_label = tk.Label(
        status_row,
        text="● Статус: запуск модулей...",
        bg=CARD_BG,
        fg=MUTED_TEXT,
        font=FONT_MAIN,
        anchor="w",
    )
    self.status_label.pack(side="left")

    self.timer_label = tk.Label(
        status_row,
        text="",
        bg=CARD_BG,
        fg="#38BDF8",
        font=FONT_BOLD,
        anchor="e",
    )
    self.timer_label.pack(side="right")

    self.mic_warning_label = tk.Label(
        self.root,
        text="🎙️ Микрофон отключён — пишите в поле ниже",
        font=("Segoe UI", 9, "bold"),
        bg="#3b2626",
        fg="#ff8a8a",
        pady=5,
    )

    self.chat_frame = tk.Frame(self.root, bg=CARD_BG, padx=8, pady=8)
    self.chat_frame.pack(fill="both", expand=True, padx=14, pady=6)

    self.log_box = scrolledtext.ScrolledText(
        self.chat_frame,
        wrap=tk.WORD,
        bg=INPUT_BG,
        fg=TEXT_COLOR,
        font=FONT_MAIN,
        relief="flat",
        state="disabled",
        padx=8,
        pady=8,
    )
    self.log_box.pack(fill="both", expand=True)

    self.log_box.tag_config(
        "user", foreground="#60A5FA", font=("Segoe UI", 10, "bold")
    )
    self.log_box.tag_config(
        "eva", foreground="#4ADE80", font=("Segoe UI", 10, "bold")
    )
    self.log_box.tag_config("sys", foreground="#94A3B8", font=("Segoe UI", 9))
    self.log_box.tag_config(
        "orange", foreground="#FB923C", font=("Segoe UI", 9, "bold")
    )
    def _copy_log_selection(event=None):
      try:
        selected = self.log_box.get(tk.SEL_FIRST, tk.SEL_LAST)
        if selected:
          self.root.clipboard_clear()
          self.root.clipboard_append(selected)
          self.root.update()
      except tk.TclError:
        pass
      return "break"

    self.log_box.bind("<Control-c>", _copy_log_selection)
    self.log_box.bind("<Control-C>", _copy_log_selection)
    self.log_box.bind(
        "<Control-KeyPress>",
        lambda e: _copy_log_selection(e) if e.keycode == 67 else None,
    )

    log_ctx = tk.Menu(
        self.root,
        tearoff=0,
        bg=CARD_BG,
        fg=TEXT_COLOR,
        activebackground=ACCENT_BLUE,
        activeforeground="white",
    )
    log_ctx.add_command(label="📋 Копировать", command=_copy_log_selection)
    self.log_box.bind(
        "<Button-3>", lambda e: log_ctx.tk_popup(e.x_root, e.y_root)
    )
    input_frame = tk.Frame(self.root, bg=CARD_BG, padx=10, pady=8)
    input_frame.pack(fill="x", padx=14, pady=(2, 12))

    self.input_box = tk.Text(
        input_frame,
        height=2,
        wrap=tk.WORD,
        bg=INPUT_BG,
        fg=TEXT_COLOR,
        insertbackground=TEXT_COLOR,
        selectbackground=ACCENT_BLUE,
        selectforeground="white",
        font=FONT_MAIN,
        relief="flat",
        padx=8,
        pady=6,
    )
    self.input_box.pack(fill="x")

    def _on_enter_press(event):
      if event.state & 0x0001:
        return None
      self._submit_user_text()
      return "break"

    self.input_box.bind("<Return>", _on_enter_press)
    self.input_box.bind("<KP_Enter>", _on_enter_press)

    def _input_copy(event=None):
      try:
        sel = self.input_box.get(tk.SEL_FIRST, tk.SEL_LAST)
        if sel:
          self.root.clipboard_clear()
          self.root.clipboard_append(sel)
          self.root.update()
      except tk.TclError:
        pass
      return "break"

    def _input_paste(event=None):
      try:
        clip = self.root.clipboard_get()
        if clip:
          try:
            self.input_box.delete(tk.SEL_FIRST, tk.SEL_LAST)
          except tk.TclError:
            pass
          self.input_box.insert(tk.INSERT, clip)
      except tk.TclError:
        pass
      return "break"

    def _input_cut(event=None):
      _input_copy()
      try:
        self.input_box.delete(tk.SEL_FIRST, tk.SEL_LAST)
      except tk.TclError:
        pass
      return "break"

    def _input_select_all(event=None):
      self.input_box.tag_add(tk.SEL, "1.0", "end-1c")
      self.input_box.mark_set(tk.INSERT, "end-1c")
      self.input_box.see(tk.INSERT)
      return "break"

    def _on_input_ctrl(event):
      if event.keycode == 67:
        return _input_copy()
      if event.keycode == 86:
        return _input_paste()
      if event.keycode == 88:
        return _input_cut()
      if event.keycode == 65:
        return _input_select_all()
      return None

    self.input_box.bind("<Control-KeyPress>", _on_input_ctrl)
    input_ctx = tk.Menu(
        self.root,
        tearoff=0,
        bg=CARD_BG,
        fg=TEXT_COLOR,
        activebackground=ACCENT_BLUE,
        activeforeground="white",
    )
    input_ctx.add_command(label="📋 Вставить", command=_input_paste)
    input_ctx.add_command(label="📄 Копировать", command=_input_copy)
    input_ctx.add_command(label="✂️ Вырезать", command=_input_cut)
    input_ctx.add_separator()
    input_ctx.add_command(label="Выделить всё", command=_input_select_all)
    self.input_box.bind(
        "<Button-3>", lambda e: input_ctx.tk_popup(e.x_root, e.y_root)
    )

  def _submit_user_text(self):
    raw_text = self.input_box.get("1.0", "end-1c").strip()
    self.input_box.delete("1.0", tk.END)
    if not raw_text:
      return
    ob_hook = getattr(sys, "_eva_onboarding_input", None)
    if callable(ob_hook) and ob_hook(raw_text):
      self._append_log(f"Вы: {raw_text}")
      return
    if "что ты умеешь" in raw_text.lower():
      self.open_skills_window()
    _typed_input_queue.put(raw_text)

  def open_skills_window(self):
    self.root.update_idletasks()
    win_w = 400
    win_h = max(self.root.winfo_height(), 520)
    main_x = self.root.winfo_x()
    main_y = self.root.winfo_y()
    main_w = self.root.winfo_width()
    screen_w = self.root.winfo_screenwidth()

    pos_x = main_x + main_w + 10
    if pos_x + win_w > screen_w - 10:
      pos_x = max(10, main_x - win_w - 10)

    if self._skills_win is not None and self._skills_win.winfo_exists():
      self._skills_win.geometry(f"{win_w}x{win_h}+{pos_x}+{main_y}")
      self._skills_win.deiconify()
      self._skills_win.lift()
      return

    win = tk.Toplevel(self.root)
    win.title("📖 Что я умею")
    win.configure(bg=BG_COLOR)
    win.geometry(f"{win_w}x{win_h}+{pos_x}+{main_y}")
    win.minsize(340, 420)
    self._skills_win = win

    header = tk.Frame(win, bg=CARD_BG, padx=12, pady=10)
    header.pack(fill="x", padx=12, pady=(10, 6))
    tk.Label(
        header,
        text="📖 Что я умею",
        bg=CARD_BG,
        fg=TEXT_COLOR,
        font=FONT_TITLE,
    ).pack(side="left")

    body = tk.Frame(win, bg=CARD_BG, padx=8, pady=8)
    body.pack(fill="both", expand=True, padx=12, pady=(0, 12))

    box = scrolledtext.ScrolledText(
        body,
        wrap=tk.WORD,
        bg=INPUT_BG,
        fg=TEXT_COLOR,
        font=FONT_MAIN,
        relief="flat",
        padx=10,
        pady=10,
    )
    box.pack(fill="both", expand=True)
    box.tag_config(
        "sec_title", foreground="#38BDF8", font=("Segoe UI", 10, "bold")
    )
    box.tag_config("sec_item", foreground="#E2E8F0", font=("Segoe UI", 9))

    for title, items in _collect_all_skills():
      box.insert(tk.END, f"{title}\n", "sec_title")
      for item in items:
        box.insert(tk.END, f"{item}\n", "sec_item")
      box.insert(tk.END, "\n")

    box.config(state="disabled")

  def close_skills_window(self):
    if self._skills_win is not None and self._skills_win.winfo_exists():
      self._skills_win.destroy()
    self._skills_win = None

  def update_assistant_name(self, new_name: str):
    self._assistant_name = new_name
    self.root.title(f"{new_name} — Голосовой помощник")
    self.title_label.config(text=f"✨ {new_name}")
    if "Жду имя" in self.status_label.cget("text"):
      self.status_label.config(text=f"● Статус: Жду имя «{new_name}»...")

  def _watch_mic_status(self):
    if os.environ.get("EVA_MIC_OFF") == "1":
      if not self.mic_warning_label.winfo_ismapped():
        self.mic_warning_label.pack(
            fill="x", padx=14, pady=(2, 4), before=self.chat_frame
        )
    else:
      if self.mic_warning_label.winfo_ismapped():
        self.mic_warning_label.pack_forget()
    self.root.after(1000, self._watch_mic_status)

  def _tick_timer(self):
    upd_text = getattr(sys, "_eva_updating_status", "")
    if upd_text:
      self.status_label.config(text=f"● {upd_text}", fg="#FBBF24")
    elif "обновление" in self.status_label.cget("text").lower():
      self.status_label.config(
          text=f"● Статус: Жду имя «{self._assistant_name}»...", fg=MUTED_TEXT
      )

    rem = self._active_deadline - time.time()
    if rem > 0.1:
      sec = int(rem) + 1
      color = "#4ADE80" if sec > 5 else "#F87171"
      self.timer_label.config(text=f"⏱ Активна: {sec} сек", fg=color)
    else:
      if self.timer_label.cget("text"):
        self.timer_label.config(text="")
    self.root.after(200, self._tick_timer)

  def enqueue_log(self, line: str):
    try:
      self.root.after(0, self._append_log, line)
    except Exception:
      pass
  def _append_log(self, line: str):
    global _active_proxy_cache
    clean = re.sub(r"\[([A-Z0-9_]+)(?::\s*[^\]]+)?\]", "", line).strip()
    if not clean:
      return

    if clean.startswith("Ева:"):
      clean = f"{self._assistant_name}:{clean[4:]}"
    now_ts = time.time()
    if clean == self._last_log_text and (now_ts - self._last_log_time) < 2.5:
      return
    self._last_log_text = clean
    self._last_log_time = now_ts
    low = clean.lower()

    if "переключилась на" in low or "выбран самый быстрый канал:" in low:
      if "канал:" in low:
        _active_proxy_cache = clean.split("канал:", 1)[1].strip()
        self.refresh_balance_async()
      clean = "🌐 Прокси переключён"
      low = clean.lower()

    elif "подключено модулей исполнения:" in low:
      m = re.search(r"подключено модулей исполнения:\s*(\d+)", low)
      if m:
        clean = f"🔌 Активно модулей: {m.group(1)}"
        low = clean.lower()

    elif (
        low.startswith("[")
        or "socks5://" in low
        or "http://" in low
        or "настройка микрофона" in low
        or "модуль браузера и youtube подключён" in low
        or "загружено сообщений из памяти:" in low
        or "загрузка голосовой модели" in low
        or "проверка скорости каналов связи" in low
        or (
            "нет связи с нейросетью" in low
            and getattr(sys, "_eva_onboarding_active", False)
        )
    ):
      return

    if "слушаю продолжение" in low:
      self._active_deadline = time.time() + 10.0
      self.status_label.config(text="● Статус: Активный диалог", fg="#4ADE80")
    elif "время активного диалога вышло" in low:
      self._active_deadline = 0.0
      self.status_label.config(
          text=f"● Статус: Жду имя «{self._assistant_name}»...", fg=MUTED_TEXT
      )
      return
    elif "жду обращения" in low:
      self._active_deadline = 0.0
      self.status_label.config(
          text=f"● Статус: Жду имя «{self._assistant_name}»...", fg=MUTED_TEXT
      )
      return
    elif low.startswith("вы:"):
      self._active_deadline = 0.0
      self.status_label.config(text="● Статус: Думаю над ответом...", fg="#FBBF24")
      if "что ты умеешь" in low:
        self.open_skills_window()
    elif low.startswith(f"{self._assistant_name.lower()}:"):
      self.status_label.config(text="● Статус: Говорю...", fg="#60A5FA")

    tag = "sys"
    if clean.startswith("Вы:"):
      tag = "user"
    elif clean.startswith(f"{self._assistant_name}:"):
      tag = "eva"
    elif any(
        w in low
        for w in (
            "обновила память",
            "сохранила в память",
            "усвоила новое правило",
            "запомнила",
            "память",
            "мозг обучения",
            "🧠",
            "🎓",
            "слушаю продолжение",
            "прокси",
        )
    ):
      tag = "orange"

    ts = datetime.now().strftime("%H:%M")
    self.log_box.config(state="normal")
    self.log_box.insert(tk.END, f"[{ts}] {clean}\n", tag)
    self.log_box.see(tk.END)
    self.log_box.config(state="disabled")

    if (
        not clean.startswith("🔌 Активно модулей:")
        and clean != "🌐 Прокси переключён"
    ):
      self._chat_history.append({"ts": ts, "text": clean, "tag": tag})
      if len(self._chat_history) > 150:
        self._chat_history = self._chat_history[-150:]
      _save_ui_chat_history(self._chat_history)

  def clear_chat(self):
    self.log_box.config(state="normal")
    self.log_box.delete("1.0", tk.END)
    self.log_box.config(state="disabled")
    self._chat_history = []
    _save_ui_chat_history(self._chat_history)

  def refresh_balance_async(self):
    self.balance_label.config(text="Баланс: ...")

    def _worker():
      bal = _get_openrouter_balance()
      if bal is not None:
        txt = f"Баланс: ${bal:.4f}".replace(".", ",")
        color = "#7EE787"
      else:
        txt = "Баланс: н/д"
        color = "#F87171"
      try:
        self.root.after(
            0, lambda: self.balance_label.config(text=txt, fg=color)
        )
      except Exception:
        pass

    threading.Thread(target=_worker, daemon=True).start()

  def _on_close(self):
    try:
      with open(GUI_POS_FILE, "w", encoding="utf-8") as f:
        json.dump({"geometry": self.root.geometry()}, f)
    except Exception:
      pass
    os._exit(0)


def _format_balance_reply(bal) -> str:
  if bal is None:
    return "Не удалось получить данные о балансе OpenRouter."
  dollars = int(bal)
  cents = int(round((bal - dollars) * 100))
  if dollars == 0 and cents == 0:
    return (
        f"На балансе осталось меньше одного цента, ровно {bal:.4f} доллара."
    )
  if cents > 0:
    return f"На балансе OpenRouter {dollars} долларов и {cents} центов."
  return f"На балансе OpenRouter {dollars} долларов."


def _start_gui_thread():
  global _GUI_STARTED
  if _GUI_STARTED:
    return
  _GUI_STARTED = True
  _hide_console()

  def _run():
    global _gui_instance
    app = EvaGUI()
    _gui_instance = app
    sys.stdout = _StdoutRedirector(sys.stdout, app)
    sys.stderr = _StdoutRedirector(sys.stderr, app)
    app.root.mainloop()

  threading.Thread(target=_run, daemon=True).start()
  for _ in range(50):
    if _gui_instance is not None:
      break
    time.sleep(0.05)


def execute_tag(tag_name: str, arg: str = ""):
  if tag_name == "UI_SKILLS" and _gui_instance:
    _gui_instance.root.after(0, _gui_instance.open_skills_window)
    return True
  if tag_name == "UI_SKILLS_CLOSE" and _gui_instance:
    _gui_instance.root.after(0, _gui_instance.close_skills_window)
    return True
  if tag_name == "UI_CLEAR" and _gui_instance:
    _gui_instance.root.after(0, _gui_instance.clear_chat)
    return True
  if tag_name == "UI_BALANCE":
    bal = _get_openrouter_balance()
    if _gui_instance:
      if bal is not None:
        txt = f"Баланс: ${bal:.4f}".replace(".", ",")
        color = "#7EE787"
      else:
        txt = "Баланс: н/д"
        color = "#F87171"
      _gui_instance.root.after(
          0, lambda: _gui_instance.balance_label.config(text=txt, fg=color)
      )
    return _format_balance_reply(bal)
  return False


_start_gui_thread()
