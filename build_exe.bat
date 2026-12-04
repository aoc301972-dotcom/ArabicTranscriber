@echo off
chcp 65001 >nul
title بناء برنامج مفرغ - ArabicTranscriber
cd /d "%~dp0"

echo ===============================================
echo   بناء ArabicTranscriber.exe
echo ===============================================

where py >nul 2>nul
if %errorlevel%==0 (
    py -3.11 -m venv .venv 2>nul || py -3 -m venv .venv
) else (
    python -m venv .venv
)
if not exist ".venv\Scripts\activate.bat" (
    echo [خطأ] لم يتم العثور على Python. ثبّت Python 3.11 من python.org وفعّل خيار "Add to PATH".
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || (echo [خطأ] فشل تثبيت المكتبات & pause & exit /b 1)

pyinstaller --noconfirm --clean --windowed ^
  --name ArabicTranscriber ^
  --icon icon.ico --add-data "icon.ico;." --add-data "index.html;." ^
  --collect-all webview --collect-all clr_loader --collect-all pythonnet --hidden-import clr ^
  --collect-all faster_whisper ^
  --collect-all ctranslate2 ^
  --collect-all onnxruntime ^
  --collect-all av ^
  --collect-all tokenizers ^
  --collect-all _sounddevice_data ^
  --collect-data docx ^
  app.py || (echo [خطأ] فشل البناء & pause & exit /b 1)

echo إضافة مكتبات NVIDIA لتشغيل كرت الشاشة...
pip install "nvidia-cublas-cu12==12.*" "nvidia-cudnn-cu12==9.*"
powershell -NoProfile -Command "$nv = python -c 'import nvidia, os; print(list(nvidia.__path__)[0])'; $dst='dist/ArabicTranscriber/_internal/nvidia_dlls'; New-Item -ItemType Directory -Force -Path $dst | Out-Null; Get-ChildItem -Path $nv -Recurse -Filter *.dll | Copy-Item -Destination $dst -Force"

echo.
echo تم! البرنامج موجود في:  dist\ArabicTranscriber\ArabicTranscriber.exe

set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
    echo إنشاء ملف التثبيت Setup...
    %ISCC% installer.iss && echo ملف التثبيت: Output\ArabicTranscriber_Setup.exe
) else (
    echo لإنشاء ملف تثبيت Setup.exe ثبّت Inno Setup 6 ثم أعد تشغيل هذا الملف.
)
pause
