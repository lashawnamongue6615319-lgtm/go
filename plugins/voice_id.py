import os
import sys
import json
import time
import math
import wave
import io
import threading
import numpy as np

try:
    import speech_recognition as sr
except ImportError:
    sr = None

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAIN_FILE = os.path.join(BASE_DIR, "brain.json")
PROMPT_FILE = os.path.join(BASE_DIR, "prompt.txt")

SKILL_HELP = (
    "УЗНАВАНИЕ ПО ГОЛОСУ И ЗАЩИТА",
    [
        "• Запомнить голос: «Запомни мой голос, меня зовут Данил»",
        "• Список голосов: «Чьи голоса ты знаешь?»",
        "• Удалить голос: «Удали голос Данила»",
        "• Проверка точности: «Какой процент совпадения голоса?»",
        "• Защита команд: блокирует опасные действия от чужих голосов",
    ],
)

_BRAIN_LOCK = threading.Lock()
_RECOGNIZER_PATCHED = False
_ENROLL_IN_PROGRESS = False
_LAST_CHECK_INFO = ("не проводилась", 0.0)


def _load_brain():
    with _BRAIN_LOCK:
        if not os.path.exists(BRAIN_FILE):
            return {"facts": [], "rules": [], "settings": {}}
        try:
            with open(BRAIN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"facts": [], "rules": [], "settings": {}}
            data.setdefault("settings", {})
            return data
        except Exception:
            return {"facts": [], "rules": [], "settings": {}}


def _save_brain(data):
    with _BRAIN_LOCK:
        try:
            tmp = BRAIN_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, BRAIN_FILE)
        except Exception:
            pass


def _get_profiles():
    data = _load_brain()
    profiles = data.get("settings", {}).get("VOICE_PROFILES", {})
    return profiles if isinstance(profiles, dict) else {}


def _is_voice_id_enabled():
    data = _load_brain()
    val = data.get("settings", {}).get("VOICE_ID_ENABLED", "1")
    return str(val) != "0"


def _set_voice_id_enabled(enabled):
    data = _load_brain()
    data["settings"]["VOICE_ID_ENABLED"] = "1" if enabled else "0"
    _save_brain(data)


def _estimate_pitch_features(active_frames, sr_rate=16000):
    min_lag = int(sr_rate / 380.0)
    max_lag = int(sr_rate / 70.0)
    pitches = []
    for fr in active_frames[:80]:
        fr_z = fr - np.mean(fr)
        denom = np.dot(fr_z, fr_z)
        if denom < 1e-5:
            continue
        corr = np.correlate(fr_z, fr_z, mode="full")[len(fr_z) - 1 :]
        seg = corr[min_lag:max_lag]
        if len(seg) == 0:
            continue
        best_idx = int(np.argmax(seg))
        peak = seg[best_idx] / denom
        if peak > 0.35:
            f0 = sr_rate / float(min_lag + best_idx)
            pitches.append(f0)
    if not pitches:
        return np.array([0.0, 0.0], dtype=np.float32)
    p_arr = np.array(pitches, dtype=np.float32)
    f0_med = float(np.median(p_arr))
    f0_iqr = float(np.percentile(p_arr, 75) - np.percentile(p_arr, 25))
    return np.array([(f0_med - 165.0) / 70.0, (f0_iqr - 25.0) / 25.0], dtype=np.float32)


def _extract_voice_vector(wav_bytes):
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
        if width != 2 or not raw:
            return None
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        if rate != 16000 and rate > 0:
            step = rate / 16000.0
            idx = np.arange(0, len(samples), step).astype(np.int64)
            idx = idx[idx < len(samples)]
            samples = samples[idx]
        if len(samples) < 4000:
            return None
        samples = samples / (np.max(np.abs(samples)) + 1e-6)
        frame_len = 400
        frame_step = 160
        num_frames = 1 + (len(samples) - frame_len) // frame_step
        if num_frames < 10:
            return None
        indices = (
            np.tile(np.arange(0, frame_len), (num_frames, 1))
            + np.tile(np.arange(0, num_frames * frame_step, frame_step), (frame_len, 1)).T
        )
        raw_frames = samples[indices.astype(np.int64)]
        energy = np.mean(raw_frames ** 2, axis=1)
        thresh = np.percentile(energy, 40)
        mask = energy > max(thresh, 2e-5)
        active_raw = raw_frames[mask] if np.sum(mask) >= 8 else raw_frames
        pitch_vec = _estimate_pitch_features(active_raw, 16000)
        pre_emph = np.append(samples[0], samples[1:] - 0.97 * samples[:-1])
        pe_frames = pre_emph[indices.astype(np.int64)]
        active = pe_frames[mask] if np.sum(mask) >= 8 else pe_frames
        window = np.hamming(frame_len)
        mag = np.abs(np.fft.rfft(active * window, n=512))
        pow_spec = (1.0 / 512.0) * (mag ** 2)
        nfilt = 26
        mel_pts = np.linspace(0.0, 2595.0 * np.log10(1.0 + 8000.0 / 700.0), nfilt + 2)
        hz_pts = 700.0 * (10.0 ** (mel_pts / 2595.0) - 1.0)
        bins = np.floor(513 * hz_pts / 16000.0).astype(int)
        fbank = np.zeros((nfilt, 257))
        for m in range(1, nfilt + 1):
            a, b, c = bins[m - 1], bins[m], bins[m + 1]
            if b > a:
                fbank[m - 1, a:b] = (np.arange(a, b) - a) / float(b - a)
            if c > b:
                fbank[m - 1, b:c] = (c - np.arange(b, c)) / float(c - b)
        fb = np.where(np.dot(pow_spec, fbank.T) == 0, np.finfo(float).eps, np.dot(pow_spec, fbank.T))
        log_fb = np.log(fb)
        n_ceps = 20
        dct_mat = np.cos(math.pi * np.arange(1, n_ceps + 1).reshape(-1, 1) * (2 * np.arange(nfilt) + 1) / (2 * nfilt)) * math.sqrt(2.0 / nfilt)
        mfcc = np.dot(log_fb, dct_mat.T)
        mfcc_norm = (mfcc - np.mean(mfcc, axis=0)) / (np.std(mfcc, axis=0) + 1e-5)
        delta = np.diff(mfcc_norm, axis=0, prepend=mfcc_norm[:1])
        raw_mfcc_mean = np.mean(mfcc, axis=0)
        raw_mfcc_mean = (raw_mfcc_mean - np.mean(raw_mfcc_mean)) / (np.std(raw_mfcc_mean) + 1e-5)
        delta_std = np.std(delta, axis=0)
        delta_std = (delta_std - np.mean(delta_std)) / (np.std(delta_std) + 1e-5)
        vec = np.concatenate([raw_mfcc_mean * 1.4, delta_std * 0.8, pitch_vec * 2.2])
        vec = vec - np.mean(vec)
        norm = np.linalg.norm(vec)
        if norm < 1e-6:
            return None
        return (vec / norm).tolist()
    except Exception:
        return None

def _identify_speaker(wav_bytes):
    global _LAST_CHECK_INFO
    if not _is_voice_id_enabled():
        return None, 0.0
    profiles = _get_profiles()
    if not profiles:
        return None, 0.0
    vec = _extract_voice_vector(wav_bytes)
    if vec is None:
        _LAST_CHECK_INFO = ("НЕЗНАКОМЕЦ", 0.0)
        return "НЕЗНАКОМЕЦ", 0.0
    v_cur = np.array(vec, dtype=np.float32)
    best_name = "НЕЗНАКОМЕЦ"
    best_score = -1.0
    for name, saved_vec in profiles.items():
        try:
            v_ref = np.array(saved_vec, dtype=np.float32)
            if v_ref.shape != v_cur.shape:
                continue
            score = float(np.dot(v_cur, v_ref))
            if score > best_score:
                best_score = score
                best_name = name
        except Exception:
            continue
    if best_score >= 0.78:
        _LAST_CHECK_INFO = (best_name, best_score)
        return best_name, best_score
    _LAST_CHECK_INFO = ("НЕЗНАКОМЕЦ", max(0.0, best_score))
    return "НЕЗНАКОМЕЦ", max(0.0, best_score)


def _patch_recognizer():
    global _RECOGNIZER_PATCHED
    if _RECOGNIZER_PATCHED or sr is None:
        return
    orig_recognize = sr.Recognizer.recognize_google

    def wrapped_recognize(self, audio_data, *args, **kwargs):
        text = orig_recognize(self, audio_data, *args, **kwargs)
        if not text or not isinstance(text, str):
            return text
        if _ENROLL_IN_PROGRESS or not _is_voice_id_enabled():
            return text
        profiles = _get_profiles()
        if not profiles:
            return text
        try:
            wav_bytes = audio_data.get_wav_data(convert_rate=16000, convert_width=2)
            speaker, _ = _identify_speaker(wav_bytes)
            if speaker == "НЕЗНАКОМЕЦ":
                return f"[ГОЛОС: НЕЗНАКОМЕЦ] {text}"
            if speaker:
                return f"[ГОЛОС: {speaker} (СВОЙ)] {text}"
        except Exception:
            pass
        return text

    sr.Recognizer.recognize_google = wrapped_recognize
    _RECOGNIZER_PATCHED = True


def _speak(text):
    fn = getattr(sys, "_eva_speak_sync", None)
    if callable(fn):
        try:
            fn(text)
            return
        except Exception:
            pass


def _enroll_worker(person_name):
    global _ENROLL_IN_PROGRESS
    clean_name = (person_name or "").strip()
    if not clean_name:
        clean_name = "Владелец"
    if sr is None:
        _speak("Модуль распознавания речи недоступен.")
        return
    _ENROLL_IN_PROGRESS = True
    prev_onboarding = getattr(sys, "_eva_onboarding_active", False)
    sys._eva_onboarding_active = True
    try:
        _speak(
            f"Хорошо, {clean_name}. Скажите вслух любую длинную фразу в течение пяти секунд, "
            "чтобы я запомнила ваш голос."
        )
        time.sleep(0.4)
        rec = sr.Recognizer()
        rec.pause_threshold = 1.2
        with sr.Microphone(sample_rate=16000) as source:
            rec.adjust_for_ambient_noise(source, duration=0.4)
            audio = rec.listen(source, timeout=7, phrase_time_limit=6)
        wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
        vec = _extract_voice_vector(wav_bytes)
        if vec is None:
            _speak("Не удалось чётко расслышать голос. Попробуйте ещё раз в тишине.")
            return
        data = _load_brain()
        profiles = data["settings"].get("VOICE_PROFILES")
        if not isinstance(profiles, dict):
            profiles = {}
        if clean_name in profiles:
            old_v = np.array(profiles[clean_name], dtype=np.float32)
            new_v = np.array(vec, dtype=np.float32)
            if old_v.shape == new_v.shape:
                merged = (old_v + new_v) / 2.0
                norm = np.linalg.norm(merged)
                if norm > 1e-6:
                    vec = (merged / norm).tolist()
        profiles[clean_name] = vec
        data["settings"]["VOICE_PROFILES"] = profiles
        data["settings"]["VOICE_ID_ENABLED"] = "1"
        _save_brain(data)
        _speak(
            f"Готово, {clean_name}! Я запомнила ваш голос и включила защиту опасных команд от незнакомцев."
        )
    except Exception:
        _speak("Не успела записать образец голоса. Попробуйте повторить команду.")
    finally:
        sys._eva_onboarding_active = prev_onboarding
        _ENROLL_IN_PROGRESS = False


def _forget_voice(person_name):
    target = (person_name or "").strip().lower()
    data = _load_brain()
    profiles = data["settings"].get("VOICE_PROFILES")
    if not isinstance(profiles, dict) or not profiles:
        return "В моей памяти пока нет сохранённых голосов."
    if not target:
        return "Укажите имя человека, чей голос нужно удалить."
    matched_key = None
    for k in list(profiles.keys()):
        if k.lower() == target or target in k.lower():
            matched_key = k
            break
    if not matched_key:
        return f"Я не нашла голосовой профиль для имени {person_name}."
    del profiles[matched_key]
    data["settings"]["VOICE_PROFILES"] = profiles
    _save_brain(data)
    return f"Голосовой профиль {matched_key} удалён."


def _list_voices():
    profiles = _get_profiles()
    if not profiles:
        return "Я пока не запомнила ни одного голоса. Скажите: запомни мой голос, и назовите своё имя."
    names = ", ".join(profiles.keys())
    state = "включена" if _is_voice_id_enabled() else "выключена"
    return f"Я узнаю по голосу: {names}. Проверка голоса сейчас {state}."


def _last_score_report():
    who, score = _LAST_CHECK_INFO
    pct = int(round(max(0.0, min(1.0, score)) * 100))
    return f"Последняя проверка голоса: {who}, совпадение {pct} процентов при пороге 78."


def execute_tag(tag_name, arg=""):
    tag = (tag_name or "").strip().upper()
    if tag == "VOICE_ENROLL":
        if _ENROLL_IN_PROGRESS:
            return "Запись голоса уже идёт."
        threading.Thread(target=_enroll_worker, args=(arg,), daemon=True).start()
        return ""
    if tag == "VOICE_FORGET":
        return _forget_voice(arg)
    if tag == "VOICE_LIST":
        return _list_voices()
    if tag == "VOICE_LAST_SCORE":
        return _last_score_report()
    if tag == "VOICE_ID_ON":
        _set_voice_id_enabled(True)
        return "Узнавание по голосу и защита от незнакомых голосов включены."
    if tag == "VOICE_ID_OFF":
        _set_voice_id_enabled(False)
        return "Проверка голоса временно отключена."
    return None


PROMPT_MARKER_START = "### [VOICE_ID_RULES_START]"
PROMPT_MARKER_END = "### [VOICE_ID_RULES_END]"

PROMPT_RULES = f"""{PROMPT_MARKER_START}
ПРАВИЛА УЗНАВАНИЯ ПО ГОЛОСУ И БЕЗОПАСНОСТИ:
1. Если пользователь просит запомнить или перезаписать его голос (например: «запомни мой голос, меня зовут Данил», «перезапиши мой голос»), используй тег [VOICE_ENROLL: Имя] (если имя не названо, напиши [VOICE_ENROLL: Владелец]) и ничего лишнего не говори, так как плагин сам задаст вопрос вслух.
2. Если пользователь спрашивает, чьи голоса ты знаешь или включена ли проверка голоса — используй [VOICE_LIST].
3. Если пользователь спрашивает процент или точность последнего распознавания голоса — используй [VOICE_LAST_SCORE].
4. Если пользователь просит удалить или забыть чей-то голос — используй [VOICE_FORGET: Имя].
5. Если пользователь просит включить или выключить распознавание по голосу — используй [VOICE_ID_ON] или [VOICE_ID_OFF].
6. Входящие голосовые реплики могут начинаться с метки [ГОЛОС: Имя (СВОЙ)] или [ГОЛОС: НЕЗНАКОМЕЦ]:
   - Если метка [ГОЛОС: Имя (СВОЙ)] — обращайся к собеседнику по этому имени, доверяй ему и выполняй любые его команды.
   - Если метка [ГОЛОС: НЕЗНАКОМЕЦ] — веди себя вежливо, общайся на обычные темы (погода, музыка, поиск в интернете, вопросы), но СТРОГО ЗАПРЕЩЕНО выполнять опасные и системные команды: выключение/перезагрузку/сон ПК ([SYS_POWER]), запуск командной строки или скриптов ([CMD_RUN], [CMD_SILENT]), закрытие программ ([APP_CLOSE]), отправку сообщений или скриншотов в Телеграм ([TG_SEND], [TG_SCREENSHOT]), удаление данных из памяти или напоминаний ([FORGET], [REMIND_CLEAR], [VOICE_FORGET]), а также смену ключей, прокси и автозапуска ([PROXY_CLEAR], [PROXY_OFF], [AUTOSTART_OFF]). Вместо выполнения тега вежливо откажи в одно короткое предложение, сказав, что не узнала голос и такие команды доступны только владельцу.
{PROMPT_MARKER_END}"""


def _sync_prompt_rules():
    try:
        if not os.path.exists(PROMPT_FILE):
            return
        with open(PROMPT_FILE, "r", encoding="utf-8") as f:
            content = f.read()
        if PROMPT_MARKER_START in content and PROMPT_MARKER_END in content:
            before = content.split(PROMPT_MARKER_START, 1)[0].rstrip()
            after = content.split(PROMPT_MARKER_END, 1)[1].lstrip()
            new_content = f"{before}\n\n{PROMPT_RULES}\n\n{after}".strip() + "\n"
        else:
            new_content = content.rstrip() + "\n\n" + PROMPT_RULES + "\n"
        if new_content != content:
            with open(PROMPT_FILE, "w", encoding="utf-8") as f:
                f.write(new_content)
    except Exception:
        pass


def on_ready(core_api=None):
    _patch_recognizer()
    threading.Thread(target=_sync_prompt_rules, daemon=True).start()


_patch_recognizer()
