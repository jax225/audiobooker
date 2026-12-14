Документация: офлайн-TTS на Silero ONNX → один exe (без PyTorch и FFmpeg)

Ниже — только проверенная на практике цепочка, которая дала рабочий архив на «чистом» ПК без Python и библиотек.

---

1. Что скачать

Что Где
Проект-библиотека silero-tts-onnx https://github.com/some1-in-here/silero-tts-onnx
Архив ONNX-модели v5_6_ru (~307 МБ) https://github.com/some1-in-here/silero-tts-onnx/releases → последний релиз → раздел Assets → ZIP с v5_6_ru

Важно: пакета silero-onnx нет в PyPI, поэтому pip install silero-onnx не работает. Библиотеку ставим локально из скачанного проекта — именно это позволяет потом упаковать её в exe.

---

2. Подготовка окружения

```powershell
mkdir C:\Users\<user>\PycharmProjects\my_tts_project
cd C:\Users\<user>\PycharmProjects\my_tts_project
py -3.14 -m venv .venv
.venv\Scripts\activate
```

Проверенные версии:

· Python 3.14.3
· silero-onnx-tts 0.10.0
· onnxruntime 1.32.0
· soundfile 0.14.0 (libsndfile 1.2.2)
· PyInstaller 6.22.3

---

3. Установка библиотеки silero-onnx из локальной папки

Скачанный проект распаковать рядом с проектом (не внутрь models):

```
PycharmProjects\
├── my_tts_project\        ← наш проект
└── silero-tts-onnx\       ← распакованный/клонированный репозиторий
```

Затем в активированном .venv:

```powershell
cd C:\Users\<user>\PycharmProjects\silero-tts-onnx
pip install .
cd C:\Users\<user>\PycharmProjects\my_tts_project
```

Проверка:

```powershell
pip list | Select-String silero
```

Должна появиться строка silero-onnx-tts 0.10.0. Зависимости (onnxruntime, numpy, soundfile, num2words) подтянутся автоматически.

---

4. Куда положить модель

Распаковать ZIP с моделью в:

```
my_tts_project\
└── models\
    └── v5_6_ru\
        ├── acoustic_v5_6_ru.onnx
        ├── vocoder_v5_6_ru.onnx
        ├── dur_predictor_v5_6_ru.onnx
        ├── pitch_predictor_v5_6_ru.onnx
        ├── silero_stress.onnx
        ├── ngram_core.onnx
        ├── bundle-v5_6_ru.json
        └── SOURCE.json
```

Итого 6 .onnx + JSON + лицензии.

---

5. Код main.py (онлайн-проверка голосов, MP3)

Проверенные моменты, которые важно не сломать:

· SileroTTS(version="v5_6_ru", model_dir=str(MODEL_DIR))
· tts.synthesize(text, speaker=voice, ssml=True) возвращает (audio, длительности) — второй элемент не sample_rate.
· Частота дискретизации фиксированная: 48000.
· MP3 пишется напрямую через soundfile (libsndfile 1.2.2), FFmpeg не нужен.
· Пути строятся от sys.executable, если запущен exe, иначе от __file__.

```python
import sys
import time
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

from silero_onnx import SileroTTS
import soundfile as sf

# --- Конфигурация ---
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).parent   # exe
else:
    BASE_DIR = Path(__file__).parent          # main.py

MODEL_DIR = BASE_DIR / "models" / "v5_6_ru"
OUTPUT_MP3 = BASE_DIR / "output.mp3"
MAX_CHARS = 900

VOICES = ["aidar", "baya", "kseniya", "eugene", "xenia"]

SPEED_MAP = {
    "-20%": "x-slow",
    "-10%": "slow",
    "+0%":  "medium",
    "+10%": "fast",
    "+20%": "x-fast",
    "+30%": "x-fast",
    "+50%": "x-fast",
}


class OnlineTTSApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Silero TTS Online — проверка голосов")
        self.root.geometry("760x560")
        self.root.resizable(True, True)

        self._tts = None
        self._busy = False
        self._build_ui()

    def _build_ui(self):
        main = ttk.Frame(self.root, padding="12")
        main.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main, text="Silero TTS Online", font=("Arial", 15, "bold")).pack(pady=(0, 10))

        frame_text = ttk.LabelFrame(main, text="Текст для озвучки (не более 900 символов)", padding="8")
        frame_text.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        self.text_area = tk.Text(frame_text, height=8, wrap=tk.WORD, font=("Arial", 11))
        self.text_area.pack(fill=tk.BOTH, expand=True)

        self.lbl_count = ttk.Label(frame_text, text=f"0 / {MAX_CHARS}", anchor=tk.E)
        self.lbl_count.pack(fill=tk.X, pady=(4, 0))

        self.text_area.bind("<KeyRelease>", self._on_text_change)
        self.text_area.bind("<<Paste>>", lambda e: self.root.after(10, self._on_text_change))

        frame_set = ttk.Frame(main)
        frame_set.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(frame_set, text="Голос:").grid(row=0, column=0, padx=(0, 6), pady=4, sticky=tk.W)
        self.voice_var = tk.StringVar(value="baya")
        ttk.Combobox(
            frame_set, textvariable=self.voice_var,
            values=VOICES, state="readonly", width=18
        ).grid(row=0, column=1, padx=(0, 20), pady=4, sticky=tk.W)

        ttk.Label(frame_set, text="Скорость:").grid(row=0, column=2, padx=(0, 6), pady=4, sticky=tk.W)
        self.speed_var = tk.StringVar(value="+0%")
        ttk.Combobox(
            frame_set, textvariable=self.speed_var,
            values=list(SPEED_MAP.keys()), state="readonly", width=10
        ).grid(row=0, column=3, padx=(0, 20), pady=4, sticky=tk.W)

        self.btn_go = ttk.Button(frame_set, text="▶ Озвучить", command=self._start)
        self.btn_go.grid(row=0, column=4, padx=4, pady=4)

        self.btn_stop = ttk.Button(frame_set, text="🛑 Остановить", command=self._stop, state=tk.DISABLED)
        self.btn_stop.grid(row=0, column=5, padx=4, pady=4)

        self.progress = ttk.Progressbar(main, orient=tk.HORIZONTAL, mode="indeterminate")
        self.progress.pack(fill=tk.X, pady=(4, 2))

        self.lbl_status = ttk.Label(main, text="Готов к работе", anchor=tk.W)
        self.lbl_status.pack(fill=tk.X, pady=(0, 6))

        frame_log = ttk.LabelFrame(main, text="Лог", padding="6")
        frame_log.pack(fill=tk.BOTH, expand=True)

        self.log_text = tk.Text(frame_log, height=7, wrap=tk.WORD, state=tk.DISABLED)
        scroll = ttk.Scrollbar(frame_log, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _log(self, msg):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _set_status(self, msg):
        self.lbl_status.config(text=msg)

    def _on_text_change(self, _event=None):
        length = len(self.text_area.get("1.0", tk.END).rstrip("\n"))
        if length > MAX_CHARS:
            self.text_area.delete(f"1.0+{MAX_CHARS}c", tk.END)
            length = MAX_CHARS
        self.lbl_count.config(text=f"{length} / {MAX_CHARS}")

    def _get_text(self):
        return self.text_area.get("1.0", tk.END).strip()

    def _ensure_model(self):
        if self._tts is not None:
            return self._tts
        if not MODEL_DIR.exists():
            raise FileNotFoundError(f"Папка с моделью не найдена: {MODEL_DIR}")

        self._set_status("Загрузка ONNX-модели...")
        self._log("⏳ Загрузка ONNX-модели...")
        self.root.update_idletasks()

        t0 = time.perf_counter()
        self._tts = SileroTTS(version="v5_6_ru", model_dir=str(MODEL_DIR))
        dt = time.perf_counter() - t0
        self._log(f"✅ Модель загружена за {dt:.1f} с")
        self._set_status("Модель загружена")
        return self._tts

    def _start(self):
        if self._busy:
            return
        text = self._get_text()
        if not text:
            messagebox.showwarning("Пусто", "Введите текст для озвучки.")
            return
        if len(text) > MAX_CHARS:
            messagebox.showerror("Слишком длинно", f"Текст длиннее {MAX_CHARS} символов.")
            return

        self._busy = True
        self.btn_go.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.progress.start(10)

        threading.Thread(
            target=self._worker,
            args=(text, self.voice_var.get(), self.speed_var.get()),
            daemon=True
        ).start()

    def _stop(self):
        self._busy = False
        self._log("⏹ Остановка запрошена (завершится после текущего шага)")
        self.btn_stop.config(state=tk.DISABLED)

    def _worker(self, text, voice, speed):
        try:
            tts = self._ensure_model()

            rate = SPEED_MAP.get(speed, "medium")
            ssml_text = f"<speak><prosody rate='{rate}'>{text}</prosody></speak>"

            self._log(f"🎤 Синтез: голос «{voice}», скорость {speed}, {len(text)} символов")
            t0 = time.perf_counter()

            # ВАЖНО: второй элемент — длительности, НЕ sample_rate
            audio, _ = tts.synthesize(ssml_text, speaker=voice, ssml=True)

            # libsndfile 1.2.2 умеет писать MP3 напрямую, без FFmpeg
            sf.write(str(OUTPUT_MP3), audio, 48000, format='MP3')

            dt = time.perf_counter() - t0
            size_kb = OUTPUT_MP3.stat().st_size / 1024

            self.root.after(
                0, self._done,
                f"🎉 Готово! {OUTPUT_MP3.name} ({size_kb:.1f} KB), генерация {dt:.2f} с"
            )
        except Exception as e:
            self.root.after(0, self._fail, str(e))

    def _done(self, msg):
        self.progress.stop()
        self._busy = False
        self.btn_go.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self._set_status(msg)
        self._log(msg)

    def _fail(self, err):
        self.progress.stop()
        self._busy = False
        self.btn_go.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self._set_status("❌ Ошибка")
        self._log(f"❌ Ошибка: {err}")
        messagebox.showerror("Ошибка генерации", err)


if __name__ == "__main__":
    root = tk.Tk()
    app = OnlineTTSApp(root)
    root.mainloop()
```

---

6. Проверка до упаковки

```powershell
cd C:\Users\<user>\PycharmProjects\my_tts_project
python main.py
```

Ввести текст → «Озвучить» → рядом появится output.mp3 (~400 КБ на фразу). Если MP3 создаётся — можно собирать exe.

---

7. Сборка exe (одна команда)

```powershell
pyinstaller --noconfirm --onedir --name OnlineTTS --collect-all onnxruntime --collect-all soundfile --collect-data silero_onnx main.py
```

Что за что отвечает:

· --onedir — папка с exe и зависимостями (проще и надёжнее, чем --onefile)
· --collect-all onnxruntime — DLL и данные ONNX Runtime
· --collect-all soundfile — libsndfile DLL (без него sf.write падает в exe)
· --collect-data silero_onnx — JSON/словари пакета

---

8. Положить модель рядом с exe

Модель в exe не вшивается — она должна лежать рядом:

```powershell
xcopy /E /I /Y "models\v5_6_ru" "dist\OnlineTTS\models\v5_6_ru"
```

Итог:

```
dist\OnlineTTS\
├── OnlineTTS.exe
├── _internal\            ← onnxruntime, soundfile, libsndfile, silero_onnx и пр.
└── models\
    └── v5_6_ru\
        ├── acoustic_v5_6_ru.onnx
        ├── vocoder_v5_6_ru.onnx
        └── ...
```

---

9. Проверка на чистом ПК

Скопировать всю папку dist\OnlineTTS\ (или её архив) на машину без Python и без установленных библиотек, запустить OnlineTTS.exe. Проверено: работает.

---

10. Итог: почему это работает без torch

· Инференс идёт через onnxruntime и ONNX-веса, torch в зависимостях нет.
· silero-onnx установлен локально из репозитория (pip install .), поэтому PyInstaller видит пакет и включает его в сборку.
· soundfile + libsndfile 1.2.2 пишут MP3 напрямую — FFmpeg не нужен.
· Модель — отдельная папка рядом с exe, пути считаются от sys.executable.

---

11. Оговорки / что не подтверждено

· Управление скоростью через SSML (SPEED_MAP, <prosody rate=...>, ssml=True) присутствует в коде, но отдельно не проверялось сравнением длительностей. Перед релизом стоит прогнать -20% / +0% / +20% и убедиться, что длительность меняется; если нет — убрать выпадающий список.
· Метод tts.synthesize_to_file(...) тоже работает (писал WAV в первых тестах), но для MP3 использован synthesize() + sf.write().
· Если на другой машине sf.write(..., format='MP3') ругнётся — проверить, что в _internal\ есть libsndfile*.dll; при необходимости добавить --collect-all _soundfile_data к команде PyInstaller.