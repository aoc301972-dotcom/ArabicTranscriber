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
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# استيراد صريح لمكتبات التنزيل حتى تضمّها أداة البناء PyInstaller داخل ملف exe
try:
    import requests, urllib3, certifi, idna, charset_normalizer  # noqa: F401
    import huggingface_hub, huggingface_hub.file_download, huggingface_hub.utils  # noqa: F401
    import tqdm, tqdm.auto, filelock, yaml, packaging, fsspec  # noqa: F401
    import tokenizers, av, onnxruntime, ctranslate2, faster_whisper  # noqa: F401
    import faster_whisper.transcribe, faster_whisper.vad, faster_whisper.audio  # noqa: F401
except Exception:
    pass

APP_TITLE = "مُفرِّغ — تفريغ وتحليل المحاورات الصوتية العربية"
APP_VERSION = "1.1.0"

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

    def transcribe(self, path, dialect, opts, progress, log, stop_event):
        prompt = DIALECTS.get(dialect, DIALECTS["تلقائي (عربي عام)"])
        if opts.get("custom_words"):
            prompt += " " + opts["custom_words"]
        segments_iter, info = self.model.transcribe(
            path,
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
        log(f"مدة الملف: {fmt_ts(duration)}")
        segs = []
        for s in segments_iter:
            if stop_event.is_set():
                log("تم الإيقاف بطلب المستخدم.")
                break
            text = s.text.strip()
            if not text:
                continue
            conf = max(0.0, min(1.0, 1.0 + (s.avg_logprob or 0) / 1.5))
            segs.append({"start": s.start, "end": s.end, "text": text, "confidence": round(conf, 2)})
            if duration:
                progress(min(100.0, 100.0 * s.end / duration), segs[-1])
        return segs, duration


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
def export_txt(path, results, with_ts=True):
    with open(path, "w", encoding="utf-8-sig") as f:
        for r in results:
            f.write(f"### {r['name']}\n\n")
            for t in r["turns"]:
                f.write((f"[{fmt_ts(t['start'])} - {fmt_ts(t['end'])}] " if with_ts else "") + t["text"] + "\n\n")
            f.write(analysis_report(r["analysis"], r["name"]) + "\n\n")


def export_srt(path, results):
    with open(path, "w", encoding="utf-8-sig") as f:
        i = 1
        for r in results:
            for s in r["segments"]:
                f.write(f"{i}\n{fmt_ts(s['start'], True)} --> {fmt_ts(s['end'], True)}\n‫{s['text']}‬\n\n")
                i += 1


def export_json(path, results):
    out = []
    for r in results:
        a = dict(r["analysis"])
        a["low_conf"] = [s["text"] for s in a["low_conf"]]
        out.append({"file": r["name"], "segments": r["segments"],
                    "turns": [{k: v for k, v in t.items() if k != "parts"} for t in r["turns"]],
                    "analysis": a})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def export_docx(path, results):
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    def rtl(p):
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        pPr = p._p.get_or_add_pPr()
        b = OxmlElement("w:bidi")
        b.set(qn("w:val"), "1")
        pPr.append(b)
        return p

    def run(p, text, bold=False, color=None, size=13):
        r = p.add_run(text)
        r.bold = bold
        r.font.size = Pt(size)
        r.font.name = "Arial"
        rPr = r._r.get_or_add_rPr()
        rtl_el = OxmlElement("w:rtl")
        rtl_el.set(qn("w:val"), "1")
        rPr.append(rtl_el)
        fonts = rPr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rPr.append(fonts)
        fonts.set(qn("w:cs"), "Arial")
        if color:
            r.font.color.rgb = RGBColor(*color)
        return r

    doc = Document()
    for r in results:
        h = rtl(doc.add_paragraph())
        run(h, f"تفريغ: {r['name']}", bold=True, size=16)
        for t in r["turns"]:
            p = rtl(doc.add_paragraph())
            run(p, f"[{fmt_ts(t['start'])}] ", color=(0x80, 0x80, 0x80), size=10)
            run(p, t["text"])
        p = rtl(doc.add_paragraph())
        run(p, "تقرير التحليل", bold=True, size=14)
        for line in analysis_report(r["analysis"], r["name"]).splitlines()[1:]:
            run(rtl(doc.add_paragraph()), line, size=11)
        doc.add_page_break()
    doc.save(path)


# ---------------------------------------------------------------- التسجيل من المايكروفون
class Recorder:
    def __init__(self):
        self.frames = []
        self.stream = None
        self.start_time = 0

    def start(self):
        import sounddevice as sd
        self.frames = []

        def cb(indata, frames, t, status):
            self.frames.append(indata.copy())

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


# ---------------------------------------------------------------- الواجهة
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE}  v{APP_VERSION}")
        self.geometry("1100x760")
        self.minsize(900, 600)
        try:
            self.iconbitmap(default=os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icon.ico"))
        except Exception:
            pass

        self.engine = Engine()
        self.recorder = Recorder()
        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.results = []
        self.files = []
        self.settings = load_settings()

        self.font = ("Segoe UI", 11)
        self.text_font = ("Arial", 14)
        self._style()
        self._build()
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("vista" if sys.platform == "win32" else "clam")
        except Exception:
            pass
        st.configure(".", font=self.font)
        st.configure("Accent.TButton", font=("Segoe UI", 11, "bold"))
        st.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))

    def _build(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text=APP_TITLE, style="Title.TLabel", anchor="e").pack(fill="x")

        # ---- لوحة الملفات (يمين)
        body = ttk.Frame(self, padding=(10, 0, 10, 10))
        body.pack(fill="both", expand=True)

        side = ttk.Frame(body, width=360)
        side.pack(side="right", fill="y", padx=(10, 0))
        side.pack_propagate(False)

        lf = ttk.LabelFrame(side, text=" الملفات ", padding=8)
        lf.pack(fill="x")
        btns = ttk.Frame(lf)
        btns.pack(fill="x")
        ttk.Button(btns, text="➕ إضافة ملفات", command=self.add_files).pack(side="right", expand=True, fill="x", padx=2)
        ttk.Button(btns, text="🗑 مسح القائمة", command=self.clear_files).pack(side="right", expand=True, fill="x", padx=2)
        self.listbox = tk.Listbox(lf, height=7, font=("Segoe UI", 10), justify="right", activestyle="none")
        self.listbox.pack(fill="x", pady=(6, 0))

        self.rec_btn = ttk.Button(lf, text="🎙 تسجيل من المايكروفون", command=self.toggle_record)
        self.rec_btn.pack(fill="x", pady=(6, 0))
        self.rec_lbl = ttk.Label(lf, text="", anchor="e", foreground="#c0392b")
        self.rec_lbl.pack(fill="x")

        sf = ttk.LabelFrame(side, text=" الإعدادات ", padding=8)
        sf.pack(fill="x", pady=8)

        ttk.Label(sf, text="اللهجة", anchor="e").pack(fill="x")
        self.dialect = tk.StringVar(value=self.settings.get("dialect", "تلقائي (عربي عام)"))
        ttk.Combobox(sf, textvariable=self.dialect, values=list(DIALECTS), state="readonly", justify="right").pack(fill="x")

        ttk.Label(sf, text="نموذج التعرف على الكلام", anchor="e").pack(fill="x", pady=(6, 0))
        self.model_var = tk.StringVar(value=self.settings.get("model", "large-v3-turbo"))
        cb = ttk.Combobox(sf, textvariable=self.model_var, values=MODEL_CHOICES, justify="right")
        cb.pack(fill="x")
        self.model_note = ttk.Label(sf, text="", anchor="e", foreground="#555", font=("Segoe UI", 9))
        self.model_note.pack(fill="x")
        self.model_var.trace_add("write", lambda *a: self.model_note.config(text=MODEL_NOTES.get(self.model_var.get(), "نموذج مخصص")))
        self.model_note.config(text=MODEL_NOTES.get(self.model_var.get(), "نموذج مخصص"))

        ttk.Label(sf, text="أسماء ومصطلحات خاصة (اختياري)", anchor="e").pack(fill="x", pady=(6, 0))
        self.custom_words = tk.StringVar(value=self.settings.get("custom_words", ""))
        ttk.Entry(sf, textvariable=self.custom_words, justify="right").pack(fill="x")

        row = ttk.Frame(sf)
        row.pack(fill="x", pady=(6, 0))
        self.pause_gap = tk.DoubleVar(value=self.settings.get("pause_gap", 1.5))
        ttk.Spinbox(row, from_=0.3, to=10, increment=0.1, textvariable=self.pause_gap, width=6).pack(side="left")
        ttk.Label(row, text="فصل الفقرات بعد وقفة بالثواني", anchor="e").pack(side="right")

        self.use_gpu = tk.BooleanVar(value=self.settings.get("gpu", True))
        ttk.Checkbutton(sf, text="استخدام كرت الشاشة إن وُجد", variable=self.use_gpu).pack(anchor="e", pady=(6, 0))
        self.vad = tk.BooleanVar(value=self.settings.get("vad", True))
        ttk.Checkbutton(sf, text="تجاهل فترات الصمت والضوضاء", variable=self.vad).pack(anchor="e")
        self.show_ts = tk.BooleanVar(value=self.settings.get("ts", True))
        ttk.Checkbutton(sf, text="إظهار التوقيت في النص", variable=self.show_ts, command=self.render).pack(anchor="e")
        self.autosave = tk.BooleanVar(value=self.settings.get("autosave", True))
        ttk.Checkbutton(sf, text="حفظ ملف نصي تلقائياً بجانب كل ملف", variable=self.autosave).pack(anchor="e")

        act = ttk.Frame(side)
        act.pack(fill="x")
        self.start_btn = ttk.Button(act, text="▶  ابدأ التفريغ", style="Accent.TButton", command=self.start)
        self.start_btn.pack(fill="x", ipady=6)
        self.stop_btn = ttk.Button(act, text="⏹  إيقاف", command=self.stop, state="disabled")
        self.stop_btn.pack(fill="x", pady=(4, 0))

        ef = ttk.LabelFrame(side, text=" تصدير ", padding=8)
        ef.pack(fill="x", pady=8)
        g = ttk.Frame(ef)
        g.pack(fill="x")
        for i, (label, cmd) in enumerate([("Word", "docx"), ("نص TXT", "txt"), ("ترجمة SRT", "srt"), ("JSON", "json")]):
            ttk.Button(g, text=label, command=lambda c=cmd: self.export(c)).grid(row=i // 2, column=1 - i % 2, sticky="ew", padx=2, pady=2)
        g.columnconfigure(0, weight=1)
        g.columnconfigure(1, weight=1)
        ttk.Button(ef, text="📋 نسخ النص", command=self.copy_all).pack(fill="x", pady=(4, 0))

        # ---- منطقة النص (يسار)
        main = ttk.Frame(body)
        main.pack(side="left", fill="both", expand=True)
        nb = ttk.Notebook(main)
        nb.pack(fill="both", expand=True)

        def make_text(parent):
            fr = ttk.Frame(parent)
            t = tk.Text(fr, wrap="word", font=self.text_font, undo=True, padx=12, pady=10, spacing1=4, spacing3=6)
            sb = ttk.Scrollbar(fr, command=t.yview)
            t.configure(yscrollcommand=sb.set)
            sb.pack(side="left", fill="y")
            t.pack(side="right", fill="both", expand=True)
            t.tag_configure("rtl", justify="right")
            t.tag_configure("ts", foreground="#888", font=("Consolas", 10))
            t.tag_configure("head", font=("Arial", 16, "bold"), foreground="#1f4e79")
            t.tag_configure("low", background="#fff3cd")
            return fr, t

        f1, self.text = make_text(nb)
        f2, self.report = make_text(nb)
        f3, self.logbox = make_text(nb)
        self.logbox.configure(font=("Segoe UI", 10))
        nb.add(f1, text="  النص المُفرَّغ  ")
        nb.add(f2, text="  التحليل  ")
        nb.add(f3, text="  السجل  ")

        bot = ttk.Frame(self, padding=(10, 0, 10, 8))
        bot.pack(fill="x")
        self.progress = ttk.Progressbar(bot, maximum=100)
        self.progress.pack(fill="x")
        self.status = ttk.Label(bot, text="جاهز. أضف ملفاً صوتياً أو سجّل من المايكروفون ثم اضغط «ابدأ التفريغ».", anchor="e")
        self.status.pack(fill="x")

        self.log(f"مجلد النماذج: {MODELS_DIR}")
        self.log("ملاحظة: المقاطع المظللة بالأصفر ثقة التفريغ فيها منخفضة وتحتاج مراجعة.")

    # ----- ملفات
    def add_files(self):
        paths = filedialog.askopenfilenames(title="اختر ملفات صوتية", filetypes=AUDIO_TYPES)
        for p in paths:
            if p not in self.files:
                self.files.append(p)
                self.listbox.insert("end", os.path.basename(p))

    def clear_files(self):
        self.files.clear()
        self.listbox.delete(0, "end")

    def toggle_record(self):
        if self.recorder.stream is None:
            try:
                self.recorder.start()
            except Exception as e:
                messagebox.showerror("خطأ", f"تعذر تشغيل المايكروفون:\n{e}")
                return
            self.rec_btn.config(text="⏹ إيقاف التسجيل")
            self._tick_rec()
        else:
            path = self.recorder.stop()
            self.rec_btn.config(text="🎙 تسجيل من المايكروفون")
            self.rec_lbl.config(text="")
            if path:
                self.files.append(path)
                self.listbox.insert("end", os.path.basename(path))
                self.log(f"تم حفظ التسجيل: {path}")

    def _tick_rec(self):
        if self.recorder.stream is not None:
            self.rec_lbl.config(text=f"● جارٍ التسجيل… {fmt_ts(time.time() - self.recorder.start_time)}")
            self.after(500, self._tick_rec)

    # ----- تشغيل
    def start(self):
        if not self.files:
            messagebox.showinfo("تنبيه", "أضف ملفاً صوتياً واحداً على الأقل.")
            return
        if self.worker and self.worker.is_alive():
            return
        self._save()
        self.results = []
        self.text.delete("1.0", "end")
        self.report.delete("1.0", "end")
        self.stop_event.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        opts = {"vad": self.vad.get(), "beam": 5, "custom_words": self.custom_words.get().strip()}
        args = (list(self.files), self.model_var.get().strip(), self.use_gpu.get(), self.dialect.get(), opts, float(self.pause_gap.get()))
        self.worker = threading.Thread(target=self._run, args=args, daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_event.set()
        self.set_status("جارٍ الإيقاف…")

    def _run(self, files, model, gpu, dialect, opts, gap):
        log = lambda m: self.q.put(("log", m))
        try:
            self.q.put(("status", "جارٍ تحميل النموذج…"))
            def dl_progress(pct, msg):
                self.q.put(("progress", pct))
                self.q.put(("status", msg))
            self.engine.load(model, gpu, log, dl_progress)
            for idx, path in enumerate(files, 1):
                if self.stop_event.is_set():
                    break
                name = os.path.basename(path)
                log(f"— بدء تفريغ: {name}")
                self.q.put(("status", f"تفريغ ({idx}/{len(files)}): {name}"))
                self.q.put(("live_head", name))
                t0 = time.time()

                def progress(pct, seg):
                    self.q.put(("progress", pct))
                    self.q.put(("live", seg))

                segs, dur = self.engine.transcribe(path, dialect, opts, progress, log, self.stop_event)
                turns = group_turns(segs, gap)
                a = analyze(segs, dur)
                res = {"name": name, "path": path, "segments": segs, "turns": turns, "analysis": a}
                self.results.append(res)
                log(f"✓ انتهى «{name}» خلال {fmt_ts(time.time() - t0)} — اللهجة المقدّرة: {a['dialect']}")
                if self.autosave.get() and segs:
                    try:
                        out = os.path.splitext(path)[0] + "_تفريغ.txt"
                        export_txt(out, [res], self.show_ts.get())
                        log(f"حُفظ: {out}")
                    except Exception as e:
                        log(f"تعذر الحفظ التلقائي: {e}")
            self.q.put(("done", None))
        except Exception as e:
            log(traceback.format_exc())
            self.q.put(("error", str(e)))

    def _poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.log(val)
                elif kind == "status":
                    self.set_status(val)
                elif kind == "progress":
                    self.progress["value"] = val
                elif kind == "live_head":
                    self.text.insert("end", f"\n{val}\n", ("head", "rtl"))
                elif kind == "live":
                    self._insert_seg(val)
                    self.text.see("end")
                elif kind == "done":
                    self._finish("اكتمل التفريغ ✓")
                    self.render()
                elif kind == "error":
                    self._finish("حدث خطأ")
                    messagebox.showerror("خطأ", f"حدث خطأ أثناء التفريغ:\n{val}\n\nراجع تبويب «السجل» للتفاصيل.")
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _finish(self, msg):
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.progress["value"] = 100 if msg.startswith("اكتمل") else self.progress["value"]
        self.set_status(msg)

    def _insert_seg(self, s, end=None):
        if self.show_ts.get():
            self.text.insert("end", f"[{fmt_ts(s['start'])}] ", ("ts", "rtl"))
        tags = ("rtl", "low") if s.get("confidence", 1) < 0.55 else ("rtl",)
        self.text.insert("end", s["text"] + "\n", tags)

    def render(self):
        if not self.results:
            return
        self.text.delete("1.0", "end")
        self.report.delete("1.0", "end")
        for r in self.results:
            self.text.insert("end", f"{r['name']}\n", ("head", "rtl"))
            for t in r["turns"]:
                if self.show_ts.get():
                    self.text.insert("end", f"[{fmt_ts(t['start'])} - {fmt_ts(t['end'])}]\n", ("ts", "rtl"))
                for p in t["parts"]:
                    tags = ("rtl", "low") if p["confidence"] < 0.55 else ("rtl",)
                    self.text.insert("end", p["text"] + " ", tags)
                self.text.insert("end", "\n\n", ("rtl",))
            self.report.insert("end", analysis_report(r["analysis"], r["name"]) + "\n\n", ("rtl",))

    # ----- تصدير
    def _current_text_results(self):
        """يأخذ النص من الشاشة إذا عدّله المستخدم يدوياً (ملف واحد)."""
        return self.results

    def export(self, kind):
        if not self.results:
            messagebox.showinfo("تنبيه", "لا يوجد تفريغ لتصديره بعد.")
            return
        ext = {"docx": ".docx", "txt": ".txt", "srt": ".srt", "json": ".json"}[kind]
        base = os.path.splitext(self.results[0]["name"])[0] + "_تفريغ" + ext
        path = filedialog.asksaveasfilename(defaultextension=ext, initialfile=base, filetypes=[(kind.upper(), "*" + ext)])
        if not path:
            return
        try:
            if kind == "docx":
                export_docx(path, self.results)
            elif kind == "txt":
                export_txt(path, self.results, self.show_ts.get())
            elif kind == "srt":
                export_srt(path, self.results)
            else:
                export_json(path, self.results)
            self.set_status(f"تم الحفظ: {path}")
            if sys.platform == "win32" and messagebox.askyesno("تم", "تم الحفظ. هل تريد فتح الملف؟"):
                os.startfile(path)
        except Exception as e:
            messagebox.showerror("خطأ", f"تعذر الحفظ:\n{e}")

    def copy_all(self):
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end").strip())
        self.set_status("تم نسخ النص إلى الحافظة.")

    # ----- مساعدات
    def log(self, m):
        self.logbox.insert("end", f"{datetime.datetime.now():%H:%M:%S}  {m}\n", ("rtl",))
        self.logbox.see("end")

    def set_status(self, m):
        self.status.config(text=m)

    def _save(self):
        save_settings({
            "dialect": self.dialect.get(), "model": self.model_var.get(), "custom_words": self.custom_words.get(),
            "pause_gap": float(self.pause_gap.get()), "gpu": self.use_gpu.get(), "vad": self.vad.get(),
            "ts": self.show_ts.get(), "autosave": self.autosave.get(),
        })

    def _on_close(self):
        self._save()
        self.stop_event.set()
        if self.recorder.stream is not None:
            try:
                self.recorder.stop()
            except Exception:
                pass
        self.destroy()


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()


if __name__ == "__main__":
    main()
