# main_gui.py
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import threading
import os

from txt2html_module import create_html_from_txt
from tts_module import run_generation


class AudioBookApp:
    def __init__(self, root):
        self.root = root
        self.root.title("AudioBook Maker")
        self.root.geometry("700x600")  # Немного увеличили высоту из-за новых полей
        self.root.resizable(True, True)

        # Переменные
        self.txt_path = tk.StringVar()
        self.html_path = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.voice = tk.StringVar(value="ru-RU-SvetlanaNeural")
        self.speed = tk.StringVar(value="+0%")
        self.start_num = tk.IntVar(value=1)
        self.batch_size = tk.IntVar(value=10)  # <--- Новая переменная
        self.max_attempts = tk.IntVar(value=10)  # <--- Новая переменная

        self.generation_thread = None
        self.stop_event = threading.Event()

        self.create_widgets()

    def create_widgets(self):
        # Заголовок
        title = tk.Label(self.root, text="AudioBook Maker", font=("Arial", 16, "bold"))
        title.pack(pady=10)

        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # ----- ШАГ 1: TXT -> HTML -----
        step1_frame = ttk.LabelFrame(main_frame, text="Шаг 1: TXT → HTML", padding="10")
        step1_frame.pack(fill=tk.X, pady=(0, 10))

        # Выбор TXT
        ttk.Label(step1_frame, text="TXT файл:").grid(row=0, column=0, sticky=tk.W, pady=5)
        ttk.Entry(step1_frame, textvariable=self.txt_path, width=60).grid(row=0, column=1, padx=5)
        ttk.Button(step1_frame, text="Обзор", command=self.browse_txt).grid(row=0, column=2)

        # Кнопка создать HTML
        self.btn_create_html = ttk.Button(step1_frame, text="Создать HTML", command=self.create_html)
        self.btn_create_html.grid(row=1, column=1, pady=10)

        self.lbl_html_result = ttk.Label(step1_frame, text="")
        self.lbl_html_result.grid(row=2, column=0, columnspan=3)

        # ----- ШАГ 2: HTML -> MP3 -----
        step2_frame = ttk.LabelFrame(main_frame, text="Шаг 2: HTML → MP3", padding="10")
        step2_frame.pack(fill=tk.BOTH, expand=True)

        # Выбор HTML
        ttk.Label(step2_frame, text="HTML файл:").grid(row=0, column=0, sticky=tk.W, pady=5)
        ttk.Entry(step2_frame, textvariable=self.html_path, width=60).grid(row=0, column=1, padx=5)
        ttk.Button(step2_frame, text="Обзор", command=self.browse_html).grid(row=0, column=2)

        # Выбор папки для MP3
        ttk.Label(step2_frame, text="Папка для MP3:").grid(row=1, column=0, sticky=tk.W, pady=5)
        ttk.Entry(step2_frame, textvariable=self.output_dir, width=60).grid(row=1, column=1, padx=5)
        ttk.Button(step2_frame, text="Обзор", command=self.browse_output_dir).grid(row=1, column=2)

        # Настройки (голос, скорость, стартовый номер)
        settings_frame = ttk.Frame(step2_frame)
        settings_frame.grid(row=2, column=0, columnspan=3, pady=10, sticky=tk.W)

        # --- Первая строка настроек ---
        ttk.Label(settings_frame, text="Голос:").grid(row=0, column=0, padx=5, pady=2)
        voice_combo = ttk.Combobox(settings_frame, textvariable=self.voice, width=20,
                                   values=["ru-RU-SvetlanaNeural", "ru-RU-DariyaNeural",
                                           "ru-RU-DmitryNeural", "ru-RU-MikhailNeural"])
        voice_combo.grid(row=0, column=1, padx=5, pady=2)

        ttk.Label(settings_frame, text="Скорость:").grid(row=0, column=2, padx=5, pady=2)
        speed_combo = ttk.Combobox(settings_frame, textvariable=self.speed, width=10,
                                   values=["-20%", "-10%", "+0%", "+10%", "+20%", "+30%", "+50%"])
        speed_combo.grid(row=0, column=3, padx=5, pady=2)

        ttk.Label(settings_frame, text="Начать с номера:").grid(row=0, column=4, padx=5, pady=2)
        ttk.Entry(settings_frame, textvariable=self.start_num, width=8).grid(row=0, column=5, padx=5, pady=2)

        # --- Вторая строка настроек (под голосом) ---
        ttk.Label(settings_frame, text="Попыток на абзац:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.E)
        ttk.Entry(settings_frame, textvariable=self.max_attempts, width=5).grid(row=1, column=1, padx=5, pady=5,
                                                                                sticky=tk.W)

        # Кнопка инфо для Попыток
        btn_info_att = tk.Button(settings_frame, text="i", font=("Arial", 8, "bold"), width=2,
                                 bg="#e0e0e0", command=self.show_info_attempts)
        btn_info_att.grid(row=1, column=1, padx=(50, 0), pady=5, sticky=tk.W)

        ttk.Label(settings_frame, text="Абзацев в MP3:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.E)
        ttk.Entry(settings_frame, textvariable=self.batch_size, width=5).grid(row=1, column=3, padx=5, pady=5,
                                                                              sticky=tk.W)

        # Кнопка инфо для Батча
        btn_info_batch = tk.Button(settings_frame, text="i", font=("Arial", 8, "bold"), width=2,
                                   bg="#e0e0e0", command=self.show_info_batch)
        btn_info_batch.grid(row=1, column=3, padx=(50, 0), pady=5, sticky=tk.W)

        # Кнопки запуска и остановки
        btn_frame = ttk.Frame(step2_frame)
        btn_frame.grid(row=3, column=0, columnspan=3, pady=5)

        self.btn_start = ttk.Button(btn_frame, text="▶ Запустить озвучку", command=self.start_generation)
        self.btn_start.pack(side=tk.LEFT, padx=5)

        self.btn_stop = ttk.Button(btn_frame, text="🛑 Остановить", command=self.stop_generation, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=5)

        # Прогресс-бар
        self.progress = ttk.Progressbar(step2_frame, orient=tk.HORIZONTAL, mode='determinate')
        self.progress.grid(row=4, column=0, columnspan=3, sticky=tk.EW, pady=5)

        self.lbl_progress = ttk.Label(step2_frame, text="")
        self.lbl_progress.grid(row=5, column=0, columnspan=3)

        # Текстовое поле для лога
        log_frame = ttk.LabelFrame(step2_frame, text="Лог", padding="5")
        log_frame.grid(row=6, column=0, columnspan=3, sticky=tk.NSEW, pady=10)
        step2_frame.rowconfigure(6, weight=1)
        step2_frame.columnconfigure(0, weight=1)

        self.log_text = tk.Text(log_frame, height=10, wrap=tk.WORD)
        scrollbar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # --- Всплывающие подсказки ---
    def show_info_attempts(self):
        messagebox.showinfo(
            "Попыток на абзац",
            "Сколько раз программа попытается скачать один и тот же абзац, если сеть отвалится.\n\n"
            "Если вечером много ошибок (close code 1006), поставьте 15-20. "
            "Пауза между попытками увеличивается автоматически (30 сек, 60 сек и т.д.)."
        )

    def show_info_batch(self):
        messagebox.showinfo(
            "Абзацев в одном MP3",
            "Сколько кусочков текста (по ~1 мин) программа склеит в один файл.\n\n"
            "Например:\n"
            "1 — файлы по 1 минуте (как в первой версии)\n"
            "10 — файлы по ~10 минут (рекомендуется)\n"
            "30 — файлы по ~30 минут (для дальнобойщиков)\n\n"
            "Примечание: программа никогда не склеивает абзацы из разных глав."
        )

    # --- Логика файлов ---
    def browse_txt(self):
        filename = filedialog.askopenfilename(title="Выберите TXT файл",
                                              filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if filename:
            self.txt_path.set(filename)

    def browse_html(self):
        filename = filedialog.askopenfilename(title="Выберите HTML файл",
                                              filetypes=[("HTML files", "*.html *.htm"), ("All files", "*.*")])
        if filename:
            self.html_path.set(filename)

    def browse_output_dir(self):
        dirname = filedialog.askdirectory(title="Выберите папку для сохранения MP3")
        if dirname:
            self.output_dir.set(dirname)

    def log(self, message):
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.root.update_idletasks()

    def create_html(self):
        txt = self.txt_path.get().strip()
        if not txt:
            messagebox.showerror("Ошибка", "Выберите TXT файл")
            return

        self.btn_create_html.config(state=tk.DISABLED, text="Обработка...")
        self.lbl_html_result.config(text="")

        def worker():
            success, html_path, msg, count = create_html_from_txt(txt)
            self.root.after(0, self._create_html_done, success, html_path, msg, count)

        threading.Thread(target=worker, daemon=True).start()

    def _create_html_done(self, success, html_path, msg, count):
        self.btn_create_html.config(state=tk.NORMAL, text="Создать HTML")
        if success:
            self.lbl_html_result.config(text=f"✅ {msg} ({count} абзацев)", foreground="green")
            self.html_path.set(html_path)
            self.log(f"HTML создан: {html_path}")
        else:
            self.lbl_html_result.config(text=f"❌ {msg}", foreground="red")

    def start_generation(self):
        html = self.html_path.get().strip()
        out_dir = self.output_dir.get().strip()

        if not html:
            messagebox.showerror("Ошибка", "Выберите HTML файл")
            return
        if not out_dir:
            messagebox.showerror("Ошибка", "Выберите папку для сохранения MP3")
            return

        # Проверка настроек
        try:
            b_size = int(self.batch_size.get())
            if b_size < 1:
                raise ValueError
        except (ValueError, tk.TclError):
            messagebox.showerror("Ошибка", "«Абзацев в MP3» должно быть целым числом больше 0")
            return

        try:
            m_attempts = int(self.max_attempts.get())
            if m_attempts < 1:
                raise ValueError
        except (ValueError, tk.TclError):
            messagebox.showerror("Ошибка", "«Попыток на абзац» должно быть целым числом больше 0")
            return

        if not os.path.exists(out_dir):
            try:
                os.makedirs(out_dir)
                self.log(f"📁 Создана папка: {out_dir}")
            except Exception as e:
                messagebox.showerror("Ошибка", f"Не удалось создать папку:\n{e}")
                return

        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.progress['value'] = 0
        self.lbl_progress.config(text="")
        self.log_text.delete(1.0, tk.END)

        self.stop_event.clear()

        self.generation_thread = threading.Thread(
            target=self._generation_worker,
            args=(html, out_dir, self.voice.get(), self.speed.get(), self.start_num.get(), b_size, m_attempts),
            daemon=True
        )
        self.generation_thread.start()

    def _generation_worker(self, html, out_dir, voice, speed, start_num, batch_size, max_attempts):
        def log_callback(msg):
            self.root.after(0, self.log, msg)

        def progress_callback(current, total):
            self.root.after(0, self._update_progress, current, total)

        try:
            result = run_generation(
                html_path=html,
                output_dir=out_dir,
                voice=voice,
                speed=speed,
                start_from=start_num,
                batch_size=batch_size,
                max_attempts=max_attempts,
                log_callback=log_callback,
                progress_callback=progress_callback,
                stop_event=self.stop_event
            )
            self.root.after(0, self._generation_done, result)
        except Exception as e:
            self.root.after(0, self._generation_error, str(e))

    def _update_progress(self, current, total):
        self.progress['maximum'] = total
        self.progress['value'] = current
        self.lbl_progress.config(text=f"{current} / {total}")

    def _generation_done(self, success):
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        if success:
            self.log("🎉 Генерация завершена успешно!")
        else:
            self.log("⚠️ Генерация завершена с ошибками или была остановлена.")

    def _generation_error(self, error_msg):
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.log(f"❌ Критическая ошибка: {error_msg}")

    def stop_generation(self):
        self.stop_event.set()
        self.btn_stop.config(state=tk.DISABLED)
        self.log("⏹ Отправлен сигнал остановки...")


if __name__ == "__main__":
    root = tk.Tk()
    app = AudioBookApp(root)
    root.mainloop()