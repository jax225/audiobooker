# txt2html_module.py
import os
import re
import sys


# Ищем "Глава N. Название" по всему исходному тексту ДО разбиения на куски.
CHAPTER_PATTERN = re.compile(r'Глава\s+(\d+)\s*\.\s*(.+?)(?:\.|\n|$)')


def _make_chapter_name(number, title_text):
    """Собирает безопасное имя главы: 'Глава_1_Начало_сентября'."""
    words = title_text.strip().split()
    if len(words) > 7:
        words = words[:7]
    title = '_'.join(words)
    # Убираем пробелы и символы, недопустимые в именах файлов
    title = re.sub(r'[\\/:*?"<>|\s]+', '_', title).strip('_')
    if not title:
        return f"Глава_{number}"
    return f"Глава_{number}_{title}"


def extract_chapter_title(text):
    """Совместимость с прежним API (на случай внешних вызовов)."""
    match = CHAPTER_PATTERN.search(text)
    if not match:
        return None
    return _make_chapter_name(match.group(1), match.group(2))


def _split_text_by_chapters(text):
    """
    Разбивает исходный текст на секции по заголовкам глав.
    Возвращает [{'name': None|'Глава_1_...', 'text': '...'}, ...].
    Предисловие (до первой главы) — name=None.
    """
    matches = list(CHAPTER_PATTERN.finditer(text))
    if not matches:
        return [{'name': None, 'text': text.strip()}]

    sections = []

    preamble = text[:matches[0].start()].strip()
    if preamble:
        sections.append({'name': None, 'text': preamble})

    for i, m in enumerate(matches):
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)

        header_text = m.group(0).strip()
        body = text[body_start:body_end].strip()
        full_text = (header_text + ' ' + body).strip() if body else header_text

        name = _make_chapter_name(m.group(1), m.group(2))
        sections.append({'name': name, 'text': full_text})

    return sections


def _split_into_paragraphs(text, min_size, radius):
    """
    Жадное разбиение на абзацы по min_size+ символов
    с поиском границы предложения в окне [min_size, min_size+radius].
    Работает только внутри одной главы.
    """
    if len(text) <= min_size:
        return [text] if text.strip() else []

    paragraphs = []
    start = 0
    text_length = len(text)

    while start < text_length:
        end = min(start + min_size, text_length)
        if end < text_length:
            search_end = min(end + radius, text_length)
            best_pos = -1
            for pos in range(search_end - 1, end - 1, -1):
                if text[pos] in '.!?':
                    if pos + 1 >= text_length or text[pos + 1].isspace():
                        best_pos = pos
                        break
            if best_pos != -1:
                end = best_pos + 1
            else:
                for pos in range(search_end - 1, end - 1, -1):
                    if text[pos].isspace():
                        end = pos + 1
                        break

        paragraph = text[start:end].strip()
        if paragraph:
            paragraphs.append(paragraph)
        start = end

    return paragraphs


def _get_exe_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def create_html_from_txt(txt_path, min_size=700, search_radius=200):
    """
    Читает TXT, разбивает по главам, внутри главы — на абзацы.
    В HTML пишет:
      - маркеры границ глав:  <!-- CHAPTER_START: name --> ... <!-- CHAPTER_END: name -->
      - абзацы:               <p>текст</p>   (без data-chapter)
    Возвращает (success, html_path, message, paragraphs_count).
    """
    try:
        with open(txt_path, 'r', encoding='utf-8') as f:
            text = f.read().strip()
    except FileNotFoundError:
        return False, "", f"Файл не найден: {txt_path}", 0
    except Exception as e:
        return False, "", f"Ошибка чтения: {e}", 0

    if not text:
        return False, "", "Файл пуст", 0

    # 1) Сначала — разбиение по главам (теги начала/конца)
    sections = _split_text_by_chapters(text)

    html_lines = []
    total_paragraphs = 0

    for section in sections:
        chapter_name = section['name']
        section_text = section['text']
        if not section_text:
            continue

        # 2) Внутри главы — разбиение на куски 700+
        paragraphs = _split_into_paragraphs(section_text, min_size, search_radius)
        if not paragraphs:
            continue

        if chapter_name:
            html_lines.append(f'<!-- CHAPTER_START: {chapter_name} -->')

        for p in paragraphs:
            clean_p = ' '.join(p.split())
            if clean_p:
                html_lines.append(f'<p>{clean_p}</p>')
                total_paragraphs += 1

        if chapter_name:
            html_lines.append(f'<!-- CHAPTER_END: {chapter_name} -->')

    if total_paragraphs == 0:
        return False, "", "Не удалось получить ни одного абзаца", 0

    exe_dir = _get_exe_dir()
    base_name = os.path.splitext(os.path.basename(txt_path))[0]
    html_path = os.path.join(exe_dir, base_name + ".html")

    try:
        with open(html_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(html_lines) + '\n')
    except Exception as e:
        return False, "", f"Ошибка записи HTML: {e}", total_paragraphs

    return True, html_path, f"Создан HTML: {os.path.basename(html_path)}", total_paragraphs