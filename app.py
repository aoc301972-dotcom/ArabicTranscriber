# -*- coding: utf-8 -*-
"""
مُفرِّغ — برنامج تفريغ وتحليل المحاورات الصوتية العربية
يدعم: الفصحى، اللهجة العراقية، المصرية، السعودية/الخليجية
المحرك: faster-whisper (نموذج Whisper من OpenAI) — يعمل محلياً بدون إنترنت بعد تنزيل النموذج أول مرة.
"""
import os
import sys

# مكتبات NVIDIA (cuBLAS / cuDNN) المضمّنة مع البرنامج لتشغيل كرت الشاشة
if sys.platform == "win32":
    _base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    _nv = os.path.join(_base, "nvidia_dlls")
    if os.path.isdir(_nv):
        os.environ["PATH"] = _nv + os.pathsep + os.environ.get("PATH", "")
        try:
            os.add_dll_directory(_nv)
        except Exception:
            pass

# يجب ضبط هذه الإعدادات قبل استيراد huggingface_hub
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")            # تنزيل عادي عبر HTTP (أكثر ثباتاً داخل exe)
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # لا توجد نافذة أوامر لعرض أشرطة التقدم
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "30")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
# البرامج ذات الواجهة (بدون نافذة أوامر) ليس لها stdout/stderr — نوجّهها إلى ملف سجل
if sys.stdout is None or sys.stderr is None:
    try:
        _logdir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ArabicTranscriber")
        os.makedirs(_logdir, exist_ok=True)
        _f = open(os.path.join(_logdir, "debug.log"), "a", encoding="utf-8", buffering=1)
    except Exception:
        _f = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = _f
    if sys.stderr is None:
        sys.stderr = _f
import re
import json
import time
import wave
import queue
import threading
import datetime
import collections
import traceback
import hashlib
import functools
import mimetypes
import socket
import uuid

# استيراد صريح لمكتبات التنزيل حتى تضمّها أداة البناء PyInstaller داخل ملف exe
try:
    import requests, urllib3, certifi, idna, charset_normalizer  # noqa: F401
    import huggingface_hub, huggingface_hub.file_download, huggingface_hub.utils  # noqa: F401
    import tqdm, tqdm.auto, filelock, yaml, packaging, fsspec  # noqa: F401
    import tokenizers, av, onnxruntime, ctranslate2, faster_whisper  # noqa: F401
    import faster_whisper.transcribe, faster_whisper.vad, faster_whisper.audio  # noqa: F401
except Exception:
    pass

APP_TITLE = "مُفرِّغ"
APP_VERSION = "2.0.0"

AUDIO_TYPES = [
    ("ملفات صوت وفيديو", "*.mp3 *.wav *.m4a *.ogg *.opus *.flac *.aac *.wma *.amr *.mp4 *.mkv *.mov *.avi *.webm *.3gp"),
    ("كل الملفات", "*.*"),
]

# ---------------------------------------------------------------- المسارات
def data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "ArabicTranscriber")
    os.makedirs(d, exist_ok=True)
    return d

MODELS_DIR = os.path.join(data_dir(), "models")
RECORDINGS_DIR = os.path.join(os.path.expanduser("~"), "Documents", "ArabicTranscriber")
SETTINGS_FILE = os.path.join(data_dir(), "settings.json")

# ---------------------------------------------------------------- اللهجات
# النص التمهيدي (initial prompt) يوجّه النموذج نحو مفردات وإملاء اللهجة
DIALECTS = {
    "تلقائي (عربي عام)": "تسجيل لمحادثة باللغة العربية، وقد تحتوي على كلمات عامية.",
    "العراقية": ("هذا تسجيل لمحادثة باللهجة العراقية. شلونك؟ شكو ماكو؟ زين، هواية، كلش، "
                 "اكو، ماكو، شنو، ليش، هسه، وين، يمعود، عيوني، أغاتي، چا، گلت، بلكي، خوش."),
    "المصرية": ("ده تسجيل لمحادثة باللهجة المصرية. إزيك؟ عامل إيه؟ أيوه، لأ، كده، دلوقتي، "
                "ليه، إمتى، فين، إزاي، خلاص، يعني، بقى، أوي، عايز، مش، حاجة، كمان، بتاع."),
    "السعودية / الخليجية": ("هذا تسجيل لمحادثة باللهجة السعودية. وش لونك؟ كيف حالك؟ وش، ليش، "
                             "وين، متى، زين، مرة، كذا، الحين، يبغى، أبي، طيب، يا خوي، إيه، هالشي، عاد."),
    "الفصحى": "هذا تسجيل باللغة العربية الفصحى.",
}

# كلمات مميزة لكل لهجة — تُستخدم لتقدير اللهجة من النص بعد التفريغ
DIALECT_MARKERS = {
    "العراقية": ["شلون", "شلونك", "شكو", "ماكو", "اكو", "هواية", "كلش", "هسه", "هسة", "يمعود",
                 "شنو", "اغاتي", "أغاتي", "چا", "گلت", "بلكي", "خوش", "ويه", "عمي", "شبيك", "اريد", "أريد", "دا"],
    "المصرية": ["ازيك", "إزيك", "ايه", "إيه", "دلوقتي", "كده", "كدا", "عايز", "عاوز", "اوي", "أوي",
                "مش", "ازاي", "إزاي", "امتى", "إمتى", "فين", "بتاع", "بقى", "خالص", "حاجة", "ده", "دي", "اللي", "يا عم"],
    "السعودية / الخليجية": ["وش", "وشلون", "الحين", "يبغى", "ابغى", "أبغى", "ابي", "أبي", "مرة", "زين",
                             "كذا", "هالشي", "عاد", "يا خوي", "ترى", "واجد", "حيل", "يالله", "وشو", "ودي"],
}

ARABIC_STOPWORDS = set("""
في من على الى إلى عن ان أن إن انه أنه هذا هذه ذلك تلك هو هي هم هن انا أنا انت أنت نحن
و او أو ثم لا ما لم لن قد كان كانت يكون مع كل بعض عند لكن بس يعني اللي الي التي الذي
يا ايه إيه مش ده دي كده شو شنو وش اي أي هاي هذي هاذا هيك كذا لما اذا إذا بعد قبل حتى
كمان برضو بعدين طيب اه آه ايوه أيوه نعم لا والله شي شيء
""".split())

MODEL_CHOICES = [
    "large-v3-turbo",
    "large-v3",
    "medium",
    "small",
    "base",
]
MODEL_NOTES = {
    "large-v3-turbo": "متوازن (سريع ودقيق) — ~1.6 GB",
    "large-v3": "الأدق للهجات — بطيء على المعالج — ~3 GB",
    "medium": "متوسط — ~1.5 GB",
    "small": "سريع، دقة أقل — ~500 MB",
    "base": "الأسرع، دقة منخفضة — ~150 MB",
}


# ---------------------------------------------------------------- أدوات
def fmt_ts(sec, srt=False):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms == 1000:
        ms = 999
    if srt:
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    return f"{h:02d}:{m:02d}:{s:02d}"


def normalize_ar(word):
    word = re.sub(r"[ً-ْـ]", "", word)  # تشكيل وتطويل
    word = re.sub(r"[إأآ]", "ا", word)
    word = word.replace("ى", "ي").replace("ة", "ه")
    return word


def tokenize(text):
    return re.findall(r"[ء-ْ٠-٩ٱ-ۓa-zA-Z0-9]+", text)


def estimate_dialect(text):
    tokens = [normalize_ar(t) for t in tokenize(text)]
    joined = " " + " ".join(tokens) + " "
    scores = {}
    for dialect, markers in DIALECT_MARKERS.items():
        score = 0
        for m in markers:
            m_norm = normalize_ar(m)
            score += joined.count(" " + m_norm + " ")
        scores[dialect] = score
    total = sum(scores.values())
    if total == 0:
        return "غير محددة (غالباً فصحى أو نص قصير)", scores
    best = max(scores, key=scores.get)
    pct = round(100 * scores[best] / total)
    return f"{best} (ثقة تقريبية {pct}%)", scores


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- الصوت
SR = 16000


def load_audio(path):
    """فك ترميز أي ملف صوت/فيديو إلى عينات 16 كيلوهرتز أحادية."""
    try:
        from faster_whisper.audio import decode_audio
        return decode_audio(path, sampling_rate=SR)
    except ImportError:
        import numpy as np
        with wave.open(path, "rb") as w:   # بديل للاختبار: ملفات WAV فقط
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
            ch, rate = w.getnchannels(), w.getframerate()
        if ch > 1:
            data = data.reshape(-1, ch).mean(axis=1)
        if rate != SR:
            idx = np.linspace(0, len(data) - 1, int(len(data) * SR / rate)).astype(int)
            data = data[idx]
        return data


def media_duration(path):
    try:
        import av
        with av.open(path) as c:
            if c.duration:
                return c.duration / 1e6
            st = next((s for s in c.streams if s.type == "audio"), None)
            if st is not None and st.duration and st.time_base:
                return float(st.duration * st.time_base)
    except Exception:
        pass
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / w.getframerate()
    except Exception:
        return 0.0


# ---------------------------------------------------------------- قاموس التصحيح
DEFAULT_GLOSSARY = [
    ["صلى الله عليه و سلم", "صلى الله عليه وسلم"],
    ["انشاء الله", "إن شاء الله"],
    ["ان شاء الله", "إن شاء الله"],
    ["سبحانه و تعالى", "سبحانه وتعالى"],
    ["رضي الله عنهو", "رضي الله عنه"],
    ["بسم الله الرحمان الرحيم", "بسم الله الرحمن الرحيم"],
    ["لا إله الا الله", "لا إله إلا الله"],
    ["ابن تيميه", "ابن تيمية"],
    ["ابن القيم الجوزيه", "ابن قيم الجوزية"],
    ["الاخضري", "الأخضري"],
]
DEFAULT_TERMS = "صلى الله عليه وسلم، رضي الله عنه، رحمه الله، تعالى، ابن تيمية، ابن القيم، البخاري، مسلم، النووي، ابن حجر، الأخضري، الإسناد، الحديث، الفقه"
_TASH = "[\u064B-\u065F\u0670\u0640]*"
_LETTER = {"ا": "[اأإآٱ]", "أ": "[اأإآٱ]", "إ": "[اأإآٱ]", "آ": "[اأإآٱ]", "ي": "[يى]", "ى": "[يى]", "ه": "[هة]", "ة": "[هة]"}


def _glossary_rx(src):
    src = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", src.strip())
    parts = []
    for ch in src:
        if ch.isspace():
            parts.append(r"\s+")
        else:
            parts.append(_LETTER.get(ch, re.escape(ch)) + _TASH)
    return re.compile(r"(?<![\w\u0600-\u06FF])" + "".join(parts) + r"(?![\w\u0600-\u06FF])")


def apply_glossary(text, rules):
    n = 0
    for frm, to in rules or []:
        if not frm or not frm.strip() or to is None:
            continue
        try:
            cnt = [0]

            def rep(m, to=to):
                if m.group(0) != to:
                    cnt[0] += 1
                return to
            text = _glossary_rx(frm).sub(rep, text)
            n += cnt[0]
        except re.error:
            pass
    return text, n


# ---------------------------------------------------------------- محرك التفريغ
class Engine:
    def __init__(self):
        self.model = None
        self.model_key = None

    def load(self, name, use_gpu, log, progress=None):
        key = (name, use_gpu)
        if self.model is not None and self.model_key == key:
            return
        from faster_whisper import WhisperModel
        os.makedirs(MODELS_DIR, exist_ok=True)
        device, compute = "cpu", "int8"
        if use_gpu:
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    device, compute = "cuda", "float16"
                else:
                    log("لم يتم العثور على كرت شاشة NVIDIA مدعوم — سيتم استخدام المعالج.")
            except Exception:
                pass
        model_path = name if os.path.isdir(name) else self.download(name, log, progress)
        log(f"تحميل النموذج «{name}» على {'كرت الشاشة' if device == 'cuda' else 'المعالج'}…")
        try:
            self.model = WhisperModel(model_path, device=device, compute_type=compute,
                                      cpu_threads=os.cpu_count() or 4)
        except Exception as e:
            if device == "cuda":
                log(f"تعذر التشغيل على كرت الشاشة ({e}) — التحويل إلى المعالج.")
                self.model = WhisperModel(model_path, device="cpu", compute_type="int8",
                                          cpu_threads=os.cpu_count() or 4)
            else:
                raise
        if device == "cuda":
            # اختبار فعلي لكرت الشاشة: مكتبات NVIDIA (cuBLAS/cuDNN) لا تُحمَّل إلا عند أول تفريغ
            try:
                import numpy as np
                test_segs, _ = self.model.transcribe(np.zeros(16000, dtype=np.float32), language="ar",
                                                     vad_filter=False, beam_size=1)
                list(test_segs)
                log("كرت الشاشة يعمل ✓")
            except Exception as e:
                log(f"كرت الشاشة غير جاهز ({e}) — سيتم استخدام المعالج.")
                self.model = WhisperModel(model_path, device="cpu", compute_type="int8",
                                          cpu_threads=os.cpu_count() or 4)
        self.model_key = key
        log("تم تحميل النموذج ✓")

    PATTERNS = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

    def download(self, name, log, progress=None):
        """تنزيل النموذج مع عرض التقدم بالميغابايت، أو استخدامه مباشرة إن كان موجوداً."""
        import fnmatch
        import huggingface_hub
        try:
            from faster_whisper.utils import _MODELS
        except Exception:
            _MODELS = {}
        repo = _MODELS.get(name, name)
        os.makedirs(MODELS_DIR, exist_ok=True)
        # 1) موجود مسبقاً؟
        try:
            path = huggingface_hub.snapshot_download(repo, cache_dir=MODELS_DIR, allow_patterns=self.PATTERNS,
                                                     local_files_only=True)
            if os.path.exists(os.path.join(path, "model.bin")):
                log("النموذج موجود على الجهاز ✓")
                return path
        except Exception:
            pass
        # 2) الحجم الكلي
        total = 0
        try:
            info = huggingface_hub.HfApi().model_info(repo, files_metadata=True)
            for f in info.siblings:
                if any(fnmatch.fnmatch(f.rfilename, p) for p in self.PATTERNS):
                    total += f.size or 0
        except Exception as e:
            log(f"تعذر الاتصال بموقع النماذج: {e}")
            raise RuntimeError("تعذر الاتصال بالإنترنت لتنزيل النموذج. تأكد من الاتصال، "
                               "أو أن جدار الحماية/برنامج الحماية لا يمنع البرنامج من الوصول إلى huggingface.co")
        log(f"بدء تنزيل النموذج ({total / 1e9:.2f} GB) من huggingface.co — مرة واحدة فقط")
        repo_dir = os.path.join(MODELS_DIR, "models--" + repo.replace("/", "--"))
        result = {}

        def worker():
            try:
                result["path"] = huggingface_hub.snapshot_download(repo, cache_dir=MODELS_DIR,
                                                                   allow_patterns=self.PATTERNS)
            except Exception as e:
                result["error"] = e

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        last_size, last_change, last_log = -1, time.time(), 0
        while t.is_alive():
            t.join(1.0)
            size = 0
            for root, _, files in os.walk(repo_dir):
                for fn in files:
                    try:
                        size += os.path.getsize(os.path.join(root, fn))
                    except OSError:
                        pass
            now = time.time()
            if size != last_size:
                last_size, last_change = size, now
            pct = (100.0 * size / total) if total else 0
            if progress:
                progress(min(pct, 99.9), f"تنزيل النموذج: {size / 1e6:,.0f} من {total / 1e6:,.0f} MB ({pct:.0f}%)")
            if now - last_log > 15:
                log(f"تم تنزيل {size / 1e6:,.0f} MB من {total / 1e6:,.0f} MB")
                last_log = now
            if now - last_change > 180:
                raise RuntimeError("توقف التنزيل لأكثر من 3 دقائق. تحقق من الإنترنت ثم أعد المحاولة "
                                   "(سيكمل التنزيل من حيث توقف).")
        if "error" in result:
            raise result["error"]
        log("اكتمل تنزيل النموذج ✓")
        return result["path"]

    def transcribe(self, path, dialect, opts, progress, log, stop_event, start=None, end=None):
        prompt = DIALECTS.get(dialect, DIALECTS["تلقائي (عربي عام)"])
        if opts.get("terms"):
            prompt += " " + opts["terms"]
        prompt = prompt[:700]
        source, offset = path, 0.0
        if start or end:
            audio = load_audio(path)
            total = len(audio) / SR
            s = max(0.0, float(start or 0))
            e = min(total, float(end)) if end else total
            if e - s < 0.5:
                raise RuntimeError("المقطع المحدد قصير جداً أو خارج مدة الملف")
            source, offset = audio[int(s * SR):int(e * SR)], s
            log(f"تفريغ المقطع من {fmt_ts(s)} إلى {fmt_ts(e)} فقط")
        segments_iter, info = self.model.transcribe(
            source,
            language="ar",
            task="transcribe",
            beam_size=opts.get("beam", 5),
            vad_filter=opts.get("vad", True),
            vad_parameters=dict(min_silence_duration_ms=500),
            initial_prompt=prompt,
            condition_on_previous_text=False,
            temperature=[0.0, 0.2, 0.4, 0.6],
            no_speech_threshold=0.6,
        )
        duration = info.duration or 0.0
        log(f"مدة {'المقطع' if offset or end else 'الملف'}: {fmt_ts(duration)}")
        segs = []
        for s in segments_iter:
            if stop_event.is_set():
                log("تم الإيقاف بطلب المستخدم.")
                break
            text = s.text.strip()
            if not text:
                continue
            conf = max(0.0, min(1.0, 1.0 + (s.avg_logprob or 0) / 1.5))
            segs.append({"start": round(s.start + offset, 2), "end": round(s.end + offset, 2), "text": text, "confidence": round(conf, 2)})
            if duration:
                progress(min(100.0, 100.0 * s.end / duration), segs[-1])
        return segs, duration


class FakeEngine(Engine):
    """محرك تجريبي لاختبار الواجهة دون نموذج (MUFARRIGH_FAKE=1)."""
    def load(self, name, use_gpu, log, progress=None):
        log("محرك تجريبي")

    def transcribe(self, path, dialect, opts, progress, log, stop_event, start=None, end=None):
        audio = load_audio(path)
        total = len(audio) / SR
        s = float(start or 0)
        e = min(total, float(end)) if end else total
        words = "قال الشيخ رحمه الله إن العلم صلى الله عليه و سلم انشاء الله نبدأ الدرس في باب الطهارة وهو من أهم الأبواب".split()
        segs, t, i = [], s, 0
        while t < e - 0.5 and not stop_event.is_set():
            d = min(3.0 + (i % 3), e - t)
            txt = " ".join(words[(i * 4) % len(words):(i * 4) % len(words) + 6])
            segs.append({"start": round(t, 2), "end": round(t + d - (1.8 if i % 4 == 3 else 0.2), 2), "text": txt, "confidence": 0.4 if i % 5 == 2 else 0.9})
            progress(100 * (t + d - s) / max(0.1, e - s), segs[-1])
            t += d
            i += 1
            time.sleep(0.05)
        return segs, e - s


# ---------------------------------------------------------------- التحليل
def group_turns(segs, pause_gap):
    """تقسيم الكلام إلى مقاطع/أدوار حسب الوقفات الطويلة بين الجمل."""
    turns = []
    for s in segs:
        if turns and s["start"] - turns[-1]["end"] < pause_gap:
            turns[-1]["end"] = s["end"]
            turns[-1]["text"] += " " + s["text"]
            turns[-1]["parts"].append(s)
        else:
            turns.append({"start": s["start"], "end": s["end"], "text": s["text"], "parts": [s]})
    return turns


def analyze(segs, duration):
    text = " ".join(s["text"] for s in segs)
    words = tokenize(text)
    speech_time = sum(s["end"] - s["start"] for s in segs)
    pauses = [segs[i]["start"] - segs[i - 1]["end"] for i in range(1, len(segs))]
    long_pauses = [p for p in pauses if p >= 2.0]
    freq = collections.Counter(
        normalize_ar(w) for w in words if len(w) > 2 and normalize_ar(w) not in {normalize_ar(x) for x in ARABIC_STOPWORDS}
    )
    low_conf = [s for s in segs if s["confidence"] < 0.55]
    dialect, scores = estimate_dialect(text)
    questions = len(re.findall(r"[؟?]", text))
    return {
        "duration": duration,
        "speech_time": speech_time,
        "silence_time": max(0.0, duration - speech_time),
        "segments": len(segs),
        "words": len(words),
        "wpm": (len(words) / (speech_time / 60.0)) if speech_time > 0 else 0,
        "long_pauses": len(long_pauses),
        "questions": questions,
        "top_words": freq.most_common(15),
        "low_conf": low_conf,
        "dialect": dialect,
        "dialect_scores": scores,
        "avg_conf": (sum(s["confidence"] for s in segs) / len(segs)) if segs else 0,
    }


def analysis_report(a, name=""):
    L = []
    L.append(f"══════ تقرير التحليل {('— ' + name) if name else ''} ══════")
    L.append(f"المدة الكلية: {fmt_ts(a['duration'])}")
    L.append(f"زمن الكلام الفعلي: {fmt_ts(a['speech_time'])}   |   الصمت: {fmt_ts(a['silence_time'])}")
    L.append(f"عدد الجمل/المقاطع: {a['segments']}   |   عدد الكلمات: {a['words']}")
    L.append(f"سرعة الكلام: {a['wpm']:.0f} كلمة/دقيقة")
    L.append(f"الوقفات الطويلة (أكثر من ثانيتين): {a['long_pauses']}   |   الأسئلة المكتشفة: {a['questions']}")
    L.append(f"اللهجة المقدّرة: {a['dialect']}")
    sc = "، ".join(f"{k}: {v}" for k, v in a["dialect_scores"].items())
    L.append(f"   مؤشرات اللهجات: {sc}")
    L.append(f"متوسط الثقة في التفريغ: {a['avg_conf'] * 100:.0f}%")
    if a["top_words"]:
        L.append("الكلمات الأكثر تكراراً: " + "، ".join(f"{w} ({c})" for w, c in a["top_words"]))
    if a["low_conf"]:
        L.append(f"مقاطع تحتاج مراجعة (ثقة منخفضة): {len(a['low_conf'])}")
        for s in a["low_conf"][:10]:
            L.append(f"   [{fmt_ts(s['start'])}] {s['text']}")
    return "\n".join(L)


# ---------------------------------------------------------------- التصدير
def paragraphs(segs, gap):
    """الفقرات كما تظهر في المحرر: تبدأ فقرة جديدة بعد وقفة طويلة، أو حيث اختار المستخدم، وتُدمج حيث ألغى ذلك."""
    out, prev = [], None
    for s in segs:
        if not s["text"].strip():
            continue
        brk = prev is None or (s["start"] - prev["end"] >= gap)
        if s.get("para") is True:
            brk = True
        elif s.get("para") is False and prev is not None:
            brk = False
        if brk:
            out.append({"start": s["start"], "end": s["end"], "text": s["text"], "parts": [s]})
        else:
            out[-1]["end"] = s["end"]
            out[-1]["text"] += " " + s["text"]
            out[-1]["parts"].append(s)
        prev = s
    return out


def _turns(r, gap):
    return paragraphs(r["segments"], gap)


def _range_label(r):
    if r.get("start") or r.get("end"):
        return f"المقطع من {fmt_ts(r.get('start') or 0)} إلى {fmt_ts(r.get('end') or r.get('duration') or 0)}"
    return ""


def export_txt(path, results, with_ts=True, gap=1.5, with_report=True):
    with open(path, "w", encoding="utf-8-sig") as f:
        for r in results:
            f.write(f"### {r['title'] or r['name']}\n")
            if _range_label(r):
                f.write(_range_label(r) + "\n")
            f.write("\n")
            for t in _turns(r, gap):
                f.write((f"[{fmt_ts(t['start'])} - {fmt_ts(t['end'])}] " if with_ts else "") + t["text"] + "\n\n")
            if with_report:
                f.write(analysis_report(analyze(r["segments"], r["duration"]), r["name"]) + "\n\n")


def export_srt(path, results, **_):
    with open(path, "w", encoding="utf-8-sig") as f:
        i = 1
        for r in results:
            for s in r["segments"]:
                if not s["text"].strip():
                    continue
                f.write(f"{i}\n{fmt_ts(s['start'], True)} --> {fmt_ts(s['end'], True)}\n‫{s['text']}‬\n\n")
                i += 1


def export_json(path, results, gap=1.5, **_):
    out = []
    for r in results:
        a = analyze(r["segments"], r["duration"])
        a["low_conf"] = [s["text"] for s in a["low_conf"]]
        out.append({"file": r["name"], "title": r.get("title"), "speaker": r.get("speaker"), "range": [r.get("start"), r.get("end")],
                    "segments": r["segments"], "paragraphs": [{k: v for k, v in t.items() if k != "parts"} for t in _turns(r, gap)], "analysis": a})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def export_docx(path, results, with_ts=False, gap=1.5, with_report=True, font="Noto Naskh Arabic", size=15, meta=True):
    """ملف Word منسق: عنوان بنمط «عنوان 1» (تتعرف عليه مكتبة الباحث)، وبيانات، وفقرات، وتقرير اختياري."""
    from docx import Document
    from docx.shared import Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    def rtl(p, align=WD_ALIGN_PARAGRAPH.JUSTIFY):
        p.alignment = align
        pPr = p._p.get_or_add_pPr()
        b = OxmlElement("w:bidi")
        b.set(qn("w:val"), "1")
        pPr.append(b)
        return p

    def run(p, text, bold=False, color=None, sz=None, f=None):
        r = p.add_run(text)
        r.bold = bold
        r.font.size = Pt(sz or size)
        r.font.name = f or font
        rPr = r._r.get_or_add_rPr()
        el = OxmlElement("w:rtl")
        el.set(qn("w:val"), "1")
        rPr.append(el)
        fonts = rPr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rPr.append(fonts)
        for k in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(k), f or font)
        if bold:
            bcs = OxmlElement("w:bCs")
            rPr.append(bcs)
        szcs = OxmlElement("w:szCs")
        szcs.set(qn("w:val"), str(int((sz or size) * 2)))
        rPr.append(szcs)
        if color:
            r.font.color.rgb = RGBColor(*color)
        return r

    doc = Document()
    sec = doc.sections[0]
    sec.right_margin = sec.left_margin = Cm(2.2)
    try:
        sec._sectPr.append(OxmlElement("w:bidi"))
    except Exception:
        pass
    st = doc.styles["Normal"]
    st.font.name = font
    st.font.size = Pt(size)
    st.paragraph_format.space_after = Pt(8)
    st.paragraph_format.line_spacing = 1.5
    for i, r in enumerate(results):
        h = doc.add_heading(level=1)
        rtl(h, WD_ALIGN_PARAGRAPH.CENTER)
        run(h, r.get("title") or os.path.splitext(r["name"])[0], bold=True, sz=size + 7, color=(0x3B, 0x4A, 0x1C))
        if meta:
            a = analyze(r["segments"], r["duration"])
            bits = []
            if r.get("speaker"):
                bits.append(f"المتحدث: {r['speaker']}")
            bits.append(f"الملف: {r['name']}")
            if _range_label(r):
                bits.append(_range_label(r))
            bits.append(f"المدة: {fmt_ts(r['duration'])}")
            bits.append(f"تاريخ التفريغ: {datetime.date.today():%Y-%m-%d}")
            p = rtl(doc.add_paragraph(), WD_ALIGN_PARAGRAPH.CENTER)
            run(p, " • ".join(bits), sz=max(10, size - 4), color=(0x6B, 0x64, 0x50))
        for t in _turns(r, gap):
            p = rtl(doc.add_paragraph())
            if with_ts:
                run(p, f"[{fmt_ts(t['start'])}] ", sz=max(9, size - 5), color=(0x8A, 0x64, 0x17))
            run(p, t["text"])
        if with_report:
            h2 = doc.add_heading(level=2)
            rtl(h2, WD_ALIGN_PARAGRAPH.RIGHT)
            run(h2, "تقرير التحليل", bold=True, sz=size + 2, color=(0x3B, 0x4A, 0x1C))
            for line in analysis_report(analyze(r["segments"], r["duration"]), r["name"]).splitlines()[1:]:
                run(rtl(doc.add_paragraph(), WD_ALIGN_PARAGRAPH.RIGHT), line.strip(), sz=max(10, size - 3))
        if i < len(results) - 1:
            doc.add_page_break()
    doc.core_properties.title = results[0].get("title") or results[0]["name"] if results else ""
    doc.core_properties.author = (results[0].get("speaker") or "") if results else ""
    doc.save(path)


def safe_name(n):
    n = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(n or "")).strip().strip(".")
    return n[:150] or "تفريغ"


def maktaba_inbox():
    d = os.path.join(os.path.expanduser("~"), "Documents", "مكتبة الباحث - تفريغات")
    os.makedirs(d, exist_ok=True)
    return d


def maktaba_exe():
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs")):
        if base:
            p = os.path.join(base, "Maktaba", "Maktaba.exe")
            if os.path.isfile(p):
                return p
    return None


# ---------------------------------------------------------------- التسجيل من المايكروفون
class Recorder:
    def __init__(self):
        self.frames = []
        self.stream = None
        self.start_time = 0
        self.level = 0.0

    def start(self):
        import sounddevice as sd
        import numpy as np
        self.frames = []

        def cb(indata, frames, t, status):
            self.frames.append(indata.copy())
            try:
                self.level = float(np.abs(indata).mean()) / 3000.0
            except Exception:
                pass

        self.stream = sd.InputStream(samplerate=16000, channels=1, dtype="int16", callback=cb)
        self.stream.start()
        self.start_time = time.time()

    def stop(self):
        import numpy as np
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        if not self.frames:
            return None
        data = np.concatenate(self.frames, axis=0)
        os.makedirs(RECORDINGS_DIR, exist_ok=True)
        path = os.path.join(RECORDINGS_DIR, "تسجيل_" + datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + ".wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(data.tobytes())
        return path


# ---------------------------------------------------------------- خادم الصوت المحلي (للتشغيل داخل المحرر)
def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class MediaServer:
    """يقدّم ملفات الصوت المحلية للواجهة مع دعم التقديم والتأخير (Range)."""
    def __init__(self):
        from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
        self.files = {}
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                key = self.path.split("/")[-1].split("?")[0]
                p = srv.files.get(key)
                if not p or not os.path.isfile(p):
                    self.send_response(404)
                    self.end_headers()
                    return
                size = os.path.getsize(p)
                ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
                if ctype.startswith("video/"):
                    ctype = "audio/" + ctype.split("/")[1]
                rng = self.headers.get("Range")
                a, b = 0, size - 1
                if rng and rng.startswith("bytes="):
                    x, _, y = rng[6:].partition("-")
                    a = int(x) if x else 0
                    b = int(y) if y else size - 1
                    b = min(b, size - 1)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                try:
                    with open(p, "rb") as f:
                        f.seek(a)
                        left = b - a + 1
                        while left > 0:
                            chunk = f.read(min(262144, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        self.port = free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path, key=None):
        key = key or hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]
        self.files[key] = path
        return f"http://127.0.0.1:{self.port}/m/{key}"


def preview_wav(path):
    """نسخة WAV للتشغيل عندما لا يستطيع المتصفح تشغيل الصيغة الأصلية (مثل MKV أو WMA)."""
    import numpy as np
    d = os.path.join(data_dir(), "preview")
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, hashlib.sha1(path.encode("utf-8")).hexdigest()[:16] + ".wav")
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    audio = load_audio(path)
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return out


# ---------------------------------------------------------------- واجهة البرنامج
def log_file(msg):
    try:
        with open(os.path.join(data_dir(), "debug.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def safe(fn):
    @functools.wraps(fn)
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            log_file(traceback.format_exc())
            return {"__error": str(e) or e.__class__.__name__}
    return w


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


SESSION_FILE = os.path.join(data_dir(), "session.json")


class Api:
    def __init__(self, dev=False):
        self._dev = dev
        self._window = None
        self._engine = FakeEngine() if os.environ.get("MUFARRIGH_FAKE") else Engine()
        self._rec = Recorder()
        self._media = MediaServer()
        self._files = []       # {id, path, name, size, duration, start, end, status}
        self._results = []     # {id, fid, name, path, title, speaker, start, end, duration, segments}
        self._events = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._running = False
        self._settings = load_settings()
        self._last_dir = None
        s = self._settings
        if "glossary" not in s:
            s["glossary"] = [list(x) for x in DEFAULT_GLOSSARY]
        if "terms" not in s:
            s["terms"] = (s.pop("custom_words", "") or "").strip() or DEFAULT_TERMS
        self._load_session()

    # ----- عام
    def _ev(self, kind, val=None):
        with self._lock:
            self._events.append([kind, val])

    @safe
    def info(self):
        return {"version": APP_VERSION, "models": MODEL_CHOICES, "model_notes": MODEL_NOTES, "dialects": list(DIALECTS),
                "models_dir": MODELS_DIR, "maktaba": bool(maktaba_exe()), "inbox": maktaba_inbox() if sys.platform == "win32" else ""}

    @safe
    def get_settings(self):
        d = {"dialect": "تلقائي (عربي عام)", "model": "large-v3-turbo", "pause_gap": 1.5, "gpu": True, "vad": True, "ts": True,
             "autosave": True, "glossary_on": True, "font_size": 21}
        d.update(self._settings)
        return d

    @safe
    def set_settings(self, d):
        self._settings.update(d or {})
        save_settings(self._settings)
        return True

    def _dlg(self, kind, **kw):
        if self._dev:
            return None
        import webview
        fd = getattr(webview, "FileDialog", None)
        const = getattr(fd, kind) if fd is not None else getattr(webview, kind + "_DIALOG")
        for opts in (dict(kw, directory=self._last_dir or os.path.expanduser("~")), kw):
            try:
                return self._window.create_file_dialog(const, **opts)
            except Exception as e:
                log_file("dialog: " + repr(e))
        return None

    # ----- الملفات
    def _file_obj(self, p):
        return {"id": uuid.uuid4().hex[:10], "path": p, "name": os.path.basename(p), "size": os.path.getsize(p) if os.path.exists(p) else 0,
                "duration": round(media_duration(p), 2), "start": None, "end": None, "status": "ready"}

    @safe
    def pick_files(self):
        res = self._dlg("OPEN", allow_multiple=True, file_types=(
            "ملفات صوت وفيديو (*.mp3;*.wav;*.m4a;*.ogg;*.opus;*.flac;*.aac;*.wma;*.amr;*.mp4;*.mkv;*.mov;*.avi;*.webm;*.3gp)", "كل الملفات (*.*)"))
        paths = list(res) if isinstance(res, (list, tuple)) else ([res] if res else [])
        if paths:
            self._last_dir = os.path.dirname(paths[0])
        return self.add_paths(paths)

    @safe
    def add_paths(self, paths):
        known = {f["path"] for f in self._files}
        exts = (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac", ".aac", ".wma", ".amr", ".mp4", ".mkv", ".mov", ".avi", ".webm", ".3gp", ".mpeg", ".mpg", ".m4v")
        added = 0
        for p in paths or []:
            if os.path.isdir(p):
                for root, _, fs in os.walk(p):
                    for f in sorted(fs):
                        q = os.path.join(root, f)
                        if f.lower().endswith(exts) and q not in known:
                            self._files.append(self._file_obj(q)); known.add(q); added += 1
            elif os.path.isfile(p) and p not in known:
                self._files.append(self._file_obj(p)); known.add(p); added += 1
        self._save_session()
        return {"added": added, "files": self._files}

    @safe
    def files(self):
        return self._files

    @safe
    def remove_file(self, fid):
        self._files = [f for f in self._files if f["id"] != fid]
        self._save_session()
        return self._files

    @safe
    def set_range(self, fid, start, end):
        for f in self._files:
            if f["id"] == fid:
                s = float(start) if start not in (None, "") else None
                e = float(end) if end not in (None, "") else None
                if s is not None and s <= 0.05:
                    s = None
                if e is not None and f["duration"] and e >= f["duration"] - 0.05:
                    e = None
                if s is not None and e is not None and e - s < 0.5:
                    raise ValueError("وقت النهاية يجب أن يكون بعد وقت البداية")
                if s is not None and f["duration"] and s >= f["duration"]:
                    raise ValueError("وقت البداية بعد نهاية الملف")
                f["start"], f["end"] = s, e
        self._save_session()
        return self._files

    # ----- التسجيل
    @safe
    def toggle_record(self):
        if self._rec.stream is None:
            self._rec.start()
            return {"recording": True}
        p = self._rec.stop()
        if p:
            self.add_paths([p])
        return {"recording": False, "path": p, "files": self._files}

    @safe
    def rec_status(self):
        return {"recording": self._rec.stream is not None, "secs": time.time() - self._rec.start_time if self._rec.stream else 0, "level": self._rec.level}

    # ----- التفريغ
    @safe
    def start(self, fids=None):
        if self._running:
            return False
        todo = [f for f in self._files if (not fids or f["id"] in fids)]
        if not todo:
            raise RuntimeError("أضف ملفاً صوتياً واحداً على الأقل")
        self._stop.clear()
        self._running = True
        s = self.get_settings()
        threading.Thread(target=self._run, args=(todo, s), daemon=True).start()
        return True

    @safe
    def stop(self):
        self._stop.set()
        return True

    def _run(self, todo, s):
        log = lambda m: self._ev("log", m)
        try:
            self._ev("status", "جارٍ تحميل النموذج…")

            def dl(pct, msg):
                self._ev("progress", pct)
                self._ev("status", msg)
            self._engine.load(s["model"], s["gpu"], log, dl)
            terms = s.get("terms", "")
            if s.get("glossary_on"):
                terms = (terms + "، " + "، ".join(t for _, t in s.get("glossary", []) if t)).strip("، ")
            opts = {"vad": s["vad"], "beam": 5, "terms": terms}
            for idx, f in enumerate(todo, 1):
                if self._stop.is_set():
                    break
                f["status"] = "running"
                log(f"— بدء تفريغ: {f['name']}")
                self._ev("status", f"تفريغ ({idx}/{len(todo)}): {f['name']}")
                rid = uuid.uuid4().hex[:10]
                res = {"id": rid, "fid": f["id"], "name": f["name"], "path": f["path"], "title": os.path.splitext(f["name"])[0], "speaker": "",
                       "start": f["start"], "end": f["end"], "duration": 0, "segments": []}
                self._results = [r for r in self._results if r["fid"] != f["id"]]
                self._results.append(res)
                self._ev("head", {k: v for k, v in res.items() if k != "segments"})
                t0 = time.time()
                seq = [0]

                def progress(pct, seg):
                    if s.get("glossary_on"):
                        seg["text"], _ = apply_glossary(seg["text"], s.get("glossary"))
                    seg["id"] = seq[0]
                    seq[0] += 1
                    res["segments"].append(seg)
                    self._ev("progress", pct)
                    self._ev("seg", {"rid": rid, "seg": seg})

                segs, dur = self._engine.transcribe(f["path"], s["dialect"], opts, progress, log, self._stop, f["start"], f["end"])
                res["duration"] = dur
                f["status"] = "done" if not self._stop.is_set() else "ready"
                a = analyze(res["segments"], dur)
                log(f"✓ انتهى «{f['name']}» خلال {fmt_ts(time.time() - t0)} — اللهجة المقدّرة: {a['dialect']}")
                self._ev("filedone", {"rid": rid, "duration": dur})
                if s.get("autosave") and res["segments"]:
                    try:
                        out = os.path.splitext(f["path"])[0] + "_تفريغ.txt"
                        export_txt(out, [res], s.get("ts", True), float(s.get("pause_gap", 1.5)))
                        log(f"حُفظ: {out}")
                    except Exception as e:
                        log(f"تعذر الحفظ التلقائي: {e}")
                self._save_session()
            self._ev("done")
        except Exception as e:
            log_file(traceback.format_exc())
            log(traceback.format_exc())
            self._ev("error", str(e))
        finally:
            for f in todo:
                if f["status"] == "running":
                    f["status"] = "ready"
            self._running = False
            self._save_session()

    @safe
    def poll(self):
        with self._lock:
            ev, self._events = self._events, []
        rec = {"recording": self._rec.stream is not None, "secs": time.time() - self._rec.start_time if self._rec.stream else 0, "level": self._rec.level}
        return {"events": ev, "running": self._running, "rec": rec}

    # ----- النتائج والتحرير
    @safe
    def results(self):
        return self._results

    def _res(self, rid):
        r = next((x for x in self._results if x["id"] == rid), None)
        if not r:
            raise KeyError("التفريغ غير موجود")
        return r

    @safe
    def update_segment(self, rid, sid, text):
        r = self._res(rid)
        for s in r["segments"]:
            if s["id"] == sid:
                s["text"] = str(text).strip()
                s["edited"] = True
        self._save_session_later()
        return True

    @safe
    def update_result(self, rid, fields):
        r = self._res(rid)
        for k in ("title", "speaker"):
            if k in (fields or {}):
                r[k] = str(fields[k]).strip()
        self._save_session_later()
        return True

    @safe
    def set_para_break(self, rid, sid, on):
        """فرض بداية فقرة جديدة عند جملة معينة (أو إلغاء ذلك/دمجها مع ما قبلها)."""
        r = self._res(rid)
        for s in r["segments"]:
            if s["id"] == sid:
                s["para"] = bool(on) if on is not None else None
        self._save_session_later()
        return True

    @safe
    def remove_result(self, rid):
        self._results = [r for r in self._results if r["id"] != rid]
        self._save_session()
        return True

    @safe
    def apply_glossary_now(self, rid=None):
        rules = self._settings.get("glossary", [])
        n = 0
        for r in self._results:
            if rid and r["id"] != rid:
                continue
            for s in r["segments"]:
                s["text"], k = apply_glossary(s["text"], rules)
                n += k
        self._save_session()
        return {"count": n, "results": self._results}

    @safe
    def analysis(self, rid):
        r = self._res(rid)
        a = analyze(r["segments"], r["duration"])
        a["low_conf"] = [{"start": s["start"], "text": s["text"], "id": s.get("id")} for s in a["low_conf"]]
        a["report"] = analysis_report(analyze(r["segments"], r["duration"]), r["name"])
        return a

    @safe
    def media_url(self, path, preview=False):
        if preview:
            path = preview_wav(path)
        return self._media.url(path)

    # ----- التصدير
    @safe
    def export(self, kind, rids, opts):
        rs = [r for r in self._results if not rids or r["id"] in rids]
        if not rs:
            raise RuntimeError("لا يوجد تفريغ لتصديره بعد")
        ext = {"docx": ".docx", "txt": ".txt", "srt": ".srt", "json": ".json"}[kind]
        base = safe_name(rs[0].get("title") or os.path.splitext(rs[0]["name"])[0]) + ("" if kind == "docx" else "_تفريغ") + ext
        if self._dev:
            path = os.path.join(data_dir(), base)
        else:
            res = self._dlg("SAVE", save_filename=base, file_types=(f"{kind.upper()} (*{ext})",))
            path = res[0] if isinstance(res, (list, tuple)) else res
            if not path:
                return None
            if not path.lower().endswith(ext):
                path += ext
        self._do_export(kind, path, rs, opts or {})
        return path

    def _do_export(self, kind, path, rs, o):
        gap = float(self._settings.get("pause_gap", 1.5))
        if kind == "docx":
            export_docx(path, rs, with_ts=o.get("ts", False), gap=gap, with_report=o.get("report", False), font=o.get("font", "Noto Naskh Arabic"),
                        size=int(o.get("size", 15)), meta=o.get("meta", True))
        elif kind == "txt":
            export_txt(path, rs, o.get("ts", True), gap=gap, with_report=o.get("report", True))
        elif kind == "srt":
            export_srt(path, rs)
        else:
            export_json(path, rs, gap=gap)

    @safe
    def export_maktaba(self, rids, opts):
        rs = [r for r in self._results if not rids or r["id"] in rids]
        if not rs:
            raise RuntimeError("لا يوجد تفريغ لإرساله")
        out = []
        for r in rs:
            title = (opts or {}).get("title") or r.get("title") or os.path.splitext(r["name"])[0]
            speaker = (opts or {}).get("speaker") or r.get("speaker") or ""
            r2 = dict(r, title=title, speaker=speaker)
            name = safe_name(title + (" - " + speaker if speaker else "")) + ".docx"
            path = os.path.join(maktaba_inbox(), name)
            self._do_export("docx", path, [r2], {"ts": (opts or {}).get("ts", False), "report": False, "meta": True, "size": 15})
            out.append(path)
        return {"paths": out, "folder": maktaba_inbox(), "maktaba": bool(maktaba_exe())}

    @safe
    def open_maktaba(self):
        p = maktaba_exe()
        if p and sys.platform == "win32":
            os.startfile(p)
            return True
        return False

    @safe
    def show_in_folder(self, path):
        if sys.platform == "win32" and path:
            if os.path.isfile(path):
                subprocess_popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                os.startfile(path if os.path.isdir(path) else os.path.dirname(path))
        return True

    @safe
    def open_file(self, path):
        if sys.platform == "win32":
            os.startfile(path)
        return True

    # ----- حفظ الجلسة
    def _save_session(self):
        try:
            with open(SESSION_FILE, "w", encoding="utf-8") as f:
                json.dump({"files": self._files, "results": self._results}, f, ensure_ascii=False)
        except Exception as e:
            log_file("session: " + repr(e))

    _st = None

    def _save_session_later(self):
        if self._st:
            self._st.cancel()
        self._st = threading.Timer(1.0, self._save_session)
        self._st.daemon = True
        self._st.start()

    def _load_session(self):
        try:
            with open(SESSION_FILE, encoding="utf-8") as f:
                d = json.load(f)
            self._files = [x for x in d.get("files", []) if os.path.exists(x.get("path", ""))]
            for x in self._files:
                x["status"] = "done" if any(r["fid"] == x["id"] for r in d.get("results", [])) else "ready"
            self._results = d.get("results", [])
        except Exception:
            pass

    @safe
    def clear_session(self):
        self._files, self._results = [], []
        self._save_session()
        return True


def subprocess_popen(cmd):
    import subprocess
    subprocess.Popen(cmd)


def selftest(out_path):
    lines = []
    try:
        import numpy as np
        tmp = os.path.join(data_dir(), "selftest")
        os.makedirs(tmp, exist_ok=True)
        wav = os.path.join(tmp, "test.wav")
        t = np.arange(SR * 12) / SR
        with wave.open(wav, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
            w.writeframes((np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16).tobytes())
        a = load_audio(wav)
        lines.append(("OK   " if abs(len(a) / SR - 12) < .1 else "FAIL ") + f"decode {len(a) / SR:.1f}s")
        lines.append(("OK   " if abs(media_duration(wav) - 12) < .2 else "FAIL ") + f"duration {media_duration(wav):.1f}")
        txt, n = apply_glossary("قال صلى الله عليه و سلم انشاء الله", DEFAULT_GLOSSARY)
        lines.append(("OK   " if n == 2 and "وسلم" in txt and "إن شاء الله" in txt else "FAIL ") + "glossary " + txt)
        fake = FakeEngine()
        ev = threading.Event()
        segs, d = fake.transcribe(wav, "الفصحى", {}, lambda p, s: None, lambda m: None, ev, 3, 9)
        lines.append(("OK   " if segs and segs[0]["start"] >= 3 and segs[-1]["end"] <= 9.01 else "FAIL ") + f"range {segs[0]['start'] if segs else '-'}..{segs[-1]['end'] if segs else '-'}")
        for i, s in enumerate(segs):
            s["id"] = i
        r = {"id": "x", "name": "test.wav", "title": "اختبار", "speaker": "الشيخ", "start": 3, "end": 9, "duration": d, "segments": segs}
        p = os.path.join(tmp, "out.docx")
        export_docx(p, [r], gap=1.5)
        segs[1]["para"] = True
        n2 = len(paragraphs(segs, 1.5))
        lines.append(("OK   " if n2 >= 2 else "FAIL ") + f"paragraphs {n2}")
        lines.append(("OK   " if os.path.getsize(p) > 5000 else "FAIL ") + f"docx {os.path.getsize(p)}")
        import faster_whisper  # noqa: F401
        lines.append("OK   import faster_whisper")
    except Exception as e:
        lines.append("FAIL " + repr(e))
    try:
        import webview  # noqa: F401
        lines.append("OK   import webview")
    except Exception as e:
        lines.append("FAIL import webview: " + repr(e))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def run_dev(port=8767):
    from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
    api = Api(dev=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path.split("?")[0].lstrip("/") or "index.html"
            f = resource_path(*p.split("/"))
            if not os.path.isfile(f):
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(f)[0] or "application/octet-stream")
            self.end_headers()
            self.wfile.write(open(f, "rb").read())

        def do_POST(self):
            name = self.path.split("/api/")[-1]
            args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
            fn = getattr(api, name, None)
            res = fn(*args) if fn and not name.startswith("_") else {"__error": "unknown"}
            out = json.dumps(res, ensure_ascii=False, default=str).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(out)

    print(f"dev on http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def main():
    if "--selftest" in sys.argv:
        selftest(sys.argv[sys.argv.index("--selftest") + 1])
        return
    if "--dev" in sys.argv:
        run_dev()
        return
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    import webview
    api = Api()
    window = webview.create_window(APP_TITLE + " — تفريغ وتحليل المحاورات الصوتية العربية", url=resource_path("index.html"), js_api=api,
                                   width=1280, height=820, min_size=(980, 640), background_color="#F6F3EA")
    api._window = window

    def bind_drop():
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
                if paths:
                    window.evaluate_js(f"window.onDroppedPaths({json.dumps(paths, ensure_ascii=False)})")

            window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
            window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception as e:
            log_file("drop bind failed: " + repr(e))
    window.events.loaded += bind_drop

    def on_closing():
        api._stop.set()
        try:
            if api._rec.stream is not None:
                api._rec.stop()
        except Exception:
            pass
        api._save_session()
    window.events.closing += on_closing
    webview.start(gui="edgechromium", private_mode=False, http_port=free_port(), storage_path=os.path.join(data_dir(), "webview"))


if __name__ == "__main__":
    main()
