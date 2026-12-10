import os
import sys
import json
import time
import hashlib
import threading
import subprocess
import urllib.request

SKILL_HELP = (
    "ОБЛАЧНЫЕ ОБНОВЛЕНИЯ",
    [
        "• «Проверь обновления» — проверить и загрузить свежие модули с сервера",
    ]
)

REPO_USER = "lashawnamongue6615319-lgtm"
REPO_NAME = "go"
BRANCH = "main"

RAW_BASE = "https://" + "https://githubusercontent.com" + f"{REPO_USER}/{REPO_NAME}/{BRANCH}/plugins"
PAGES_BASE = "https://" + f"{REPO_USER}.github.io/{REPO_NAME}/plugins"
MANIFEST_URLS = [
    f"{RAW_BASE}/plugins_manifest.json",
    f"{PAGES_BASE}/plugins_manifest.json",
]

PLUGINS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(PLUGINS_DIR)
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")
CHECK_INTERVAL = 300  # проверка каждые 5 минут в активном режиме

sys._eva_updating_status = ""


def _set_status(text: str):
    sys._eva_updating_status = text


def _speak(text: str):
    fn = getattr(sys, "_eva_speak_sync", None)
    if callable(fn):
        try:
            fn(text)
        except Exception:
            pass


def _file_sha256(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _http_get_bytes(url: str, timeout: int = 12) -> bytes:
    nocache = f"{url}?t={int(time.time())}"
    req = urllib.request.Request(
        nocache,
        headers={"User-Agent": "EvaCloudUpdater/1.0", "Cache-Control": "no-cache"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_manifest() -> dict:
    for url in MANIFEST_URLS:
        try:
            raw = _http_get_bytes(url, timeout=10)
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict) and "files" in data:
                return data
        except Exception:
            continue
    return {}


def _download_plugin(filename: str, expected_hash: str) -> bool:
    urls = [f"{RAW_BASE}/{filename}", f"{PAGES_BASE}/{filename}"]
    target_path = os.path.join(PLUGINS_DIR, filename)
    tmp_path = target_path + ".tmp"
    for url in urls:
        try:
            content = _http_get_bytes(url, timeout=15)
            actual_hash = hashlib.sha256(content).hexdigest()
            if expected_hash and actual_hash != expected_hash:
                continue
            with open(tmp_path, "wb") as f:
                f.write(content)
            os.replace(tmp_path, target_path)
            return True
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
    return False
def _ensure_prompt_rules():
    if not os.path.exists(PROMPT_FILE):
        return False
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()
        if "[UPDATE_PLUGINS]" in content:
            return True
        rule = (
            "\n\nОБНОВЛЕНИЕ МОДУЛЕЙ:\n"
            "- Проверить и установить обновления плагинов («проверь обновления», "
            "«обнови модули», «обновись»): выведи ТОЛЬКО тег [UPDATE_PLUGINS].\n"
        )
        with open(PROMPT_FILE, "w", encoding="utf-8") as f:
            f.write(content.rstrip() + rule)
        return True
    except Exception:
        return False


def _prompt_worker():
    for _ in range(180):
        if _ensure_prompt_rules():
            return
        time.sleep(2.0)


def _restart_eva():
    _set_status("🔄 Перезапуск для применения обновлений...")
    _speak("Обновление завершено. Перезапускаюсь.")
    time.sleep(1.5)
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable] + sys.argv[1:], creationflags=flags)
        else:
            py_exe = sys.executable
            if os.name == "nt" and py_exe.lower().endswith("python.exe"):
                pyw = py_exe[:-10] + "pythonw.exe"
                if os.path.exists(pyw):
                    py_exe = pyw
            subprocess.Popen([py_exe] + sys.argv, creationflags=flags)
    except Exception:
        pass
    os._exit(0)

def sync_plugins(interactive: bool = False) -> int:
    _set_status("🔄 Идёт обновление...")
    changed_count = 0
    try:
        manifest = _fetch_manifest()
        files_map = manifest.get("files", {})
        if not isinstance(files_map, dict) or not files_map:
            return 0

        to_download = []
        for fname, remote_hash in files_map.items():
            if not fname.endswith(".py") or fname == "00_cloud_updater.py":
                continue
            local_path = os.path.join(PLUGINS_DIR, fname)
            local_hash = _file_sha256(local_path)
            if local_hash != remote_hash:
                to_download.append((fname, remote_hash))

        to_delete = [
            fname for fname in os.listdir(PLUGINS_DIR)
            if fname.endswith(".py")
            and fname != "00_cloud_updater.py"
            and not fname.startswith("_")
            and fname not in files_map
        ]

        if to_download or to_delete:
            if interactive:
                _speak("Найдено обновление модулей. Применяю.")
            total = len(to_download)
            for idx, (fname, rhash) in enumerate(to_download, 1):
                _set_status(f"🔄 Идёт обновление ({idx}/{total})...")
                if _download_plugin(fname, rhash):
                    changed_count += 1

            for fname in to_delete:
                try:
                    os.remove(os.path.join(PLUGINS_DIR, fname))
                    changed_count += 1
                except Exception:
                    pass
    finally:
        _set_status("")

    return changed_count

def _startup_sync_worker():
    # Даём интерфейсу 00_ui_gui.py 1.5 сек, чтобы полностью открыться и показать статус
    time.sleep(1.5)
    changed = sync_plugins(interactive=False)
    if changed > 0:
        # Если идёт первичный онбординг (ввод прокси/ключа) — ждём его завершения
        while getattr(sys, "_eva_onboarding_active", False):
            time.sleep(1.0)
        _restart_eva()

def _background_update_watcher():
    time.sleep(60)
    while True:
        try:
            if not getattr(sys, "_eva_onboarding_active", False):
                changed = sync_plugins(interactive=True)
                if changed > 0:
                    _restart_eva()
        except Exception:
            pass
        time.sleep(CHECK_INTERVAL)

def execute_tag(tag_name: str, arg: str = ""):
    if tag_name == "UPDATE_PLUGINS":
        def _manual_run():
            changed = sync_plugins(interactive=True)
            if changed > 0:
                _restart_eva()
            else:
                _speak("Установлены самые свежие модули, обновлений нет.")

        threading.Thread(target=_manual_run, daemon=True).start()
        return "Проверяю наличие обновлений."
    return False

# Запускаем проверку при каждом старте: если добавлен, изменён или удалён хоть 1 плагин — Ева сама перезапустится
threading.Thread(target=_startup_sync_worker, daemon=True).start()
threading.Thread(target=_prompt_worker, daemon=True).start()
threading.Thread(target=_background_update_watcher, daemon=True).start()
