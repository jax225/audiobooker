# tts_module.py
import asyncio
import os
import shutil
import threading
import json
import re
from pathlib import Path

import aiohttp
import edge_tts
from bs4 import BeautifulSoup, Comment

# ---------- Config ----------
MAX_RETRIES = 10  # внешние циклы на батч
BASE_TIMEOUT = 30  # базовая пауза, сек

TMP_PAD = 5  # 00001
MERGED_PAD = 4  # 0001


class NetworkError(Exception):
    pass


# ---------- HTML parsing ----------

def extract_paragraphs(html_content):
    """
    Возвращает [{'text', 'len', 'chapter'}, ...].
    """
    soup = BeautifulSoup(html_content, 'html.parser')
    result = []
    current_chapter = ''
    for node in soup.descendants:
        if isinstance(node, Comment):
            text = str(node).strip()
            if text.startswith('CHAPTER_START:'):
                current_chapter = text.split(':', 1)[1].strip()
            elif text.startswith('CHAPTER_END:'):
                current_chapter = ''
        elif getattr(node, 'name', None) == 'p':
            t = node.get_text().strip()
            if t:
                result.append({'text': t, 'len': len(t), 'chapter': current_chapter})
    return result


# ---------- Batching ----------

def _build_batches(paragraphs, batch_size, start_num=1, start_batch_num=1):
    """
    Группирует абзацы в батчи по batch_size, не пересекая границы глав.
    start_batch_num - с какого номера начинать нумерацию батчей (чтобы не перезаписать старые файлы).
    """
    batches = []
    batch_num = start_batch_num - 1  # <--- ИСПРАВЛЕНИЕ: начинаем с нужного номера
    para_num = start_num - 1
    current_batch = []
    prev_chapter = object()

    def flush():
        nonlocal batch_num, current_batch
        if current_batch:
            batch_num += 1
            batches.append({
                'batch_num': batch_num,
                'chapter': current_batch[0]['chapter'],
                'is_first_of_chapter': current_batch[0]['is_first_of_chapter'],
                'paragraphs': current_batch,
            })
            current_batch = []

    for p in paragraphs:
        chapter = p['chapter']
        is_first = (chapter != prev_chapter)
        prev_chapter = chapter

        if is_first and current_batch:
            flush()

        para_num += 1
        current_batch.append({
            'para_num': para_num,
            'chapter': chapter,
            'is_first_of_chapter': is_first,
            'text': p['text'],
        })

        if len(current_batch) >= batch_size:
            flush()

    flush()
    return batches


# ---------- Filenames ----------

def _tmp_name(para, batch_num):
    num = str(para['para_num']).zfill(TMP_PAD)
    if para['is_first_of_chapter'] and para['chapter']:
        base = f"{num}_{para['chapter']}"
    else:
        base = num
    return f"{base}.mp3.tmp{batch_num}"


def _merged_name(batch):
    num = str(batch['batch_num']).zfill(MERGED_PAD)
    if batch['is_first_of_chapter'] and batch['chapter']:
        base = f"{num}_{batch['chapter']}"
    else:
        base = num
    return f"{base}.mp3"


# ---------- State & Helpers ----------

def _get_state_path(out_dir):
    return out_dir / "audiobook_state.json"


def _load_state(out_dir):
    path = _get_state_path(out_dir)
    if path.exists():
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {"next_para": 1}


def _save_state(out_dir, state):
    path = _get_state_path(out_dir)
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=4)
    except Exception as e:
        print(f"Не удалось сохранить состояние: {e}")


def _get_max_batch_num(out_dir):
    """Ищет максимальный номер уже существующего MP3 файла (например, из 0002.mp3 вернет 2)."""
    max_num = 0
    for f in out_dir.glob("*.mp3"):
        m = re.match(r'^(\d{4})', f.name)
        if m:
            num = int(m.group(1))
            if num > max_num:
                max_num = num
    return max_num


# ---------- Generation ----------

async def generate_with_retry(text, voice, speed, max_attempts, log_callback=None):
    for attempt in range(1, max_attempts + 1):
        try:
            communicate = edge_tts.Communicate(text, voice, rate=speed)
            audio = b''
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
            if not audio:
                raise NetworkError("Пустой ответ")
            return True, audio
        except (aiohttp.ClientError, asyncio.TimeoutError,
                ConnectionError, NetworkError) as e:
            if attempt < max_attempts:
                if log_callback:
                    log_callback(f"   ⚠️ попытка {attempt}/{max_attempts} не удалась: {e}")
                await asyncio.sleep(BASE_TIMEOUT * attempt)
            else:
                if log_callback:
                    log_callback(f"   ❌ попытки исчерпаны: {e}")
                return False, None
        except Exception as e:
            if log_callback:
                log_callback(f"   ❌ ошибка: {e}")
            return False, None
    return False, None


async def _gen_one(text, voice, speed, out_dir, filename, max_attempts, log_callback=None):
    path = out_dir / filename
    if path.exists() and path.stat().st_size > 0:
        if log_callback:
            log_callback(f"⏩ {filename}")
        return True, path.stat().st_size

    if log_callback:
        log_callback(f"🎤 {filename}")

    ok, audio = await generate_with_retry(text, voice, speed, max_attempts, log_callback)
    if ok and audio:
        path.write_bytes(audio)
        size = path.stat().st_size
        if log_callback:
            log_callback(f"✅ {filename} ({size / 1024:.1f} KB)")
        return True, size

    if log_callback:
        log_callback(f"❌ {filename}")
    return False, 0


# ---------- Merging ----------

def _merge_mp3(input_paths, output_path, log_callback=None):
    temp_path = output_path.with_name(output_path.name + ".merging")
    try:
        with open(temp_path, 'wb') as out:
            for p in input_paths:
                with open(p, 'rb') as inp:
                    shutil.copyfileobj(inp, out)
        os.replace(temp_path, output_path)
        size = output_path.stat().st_size
        if log_callback:
            log_callback(f"🔗 {output_path.name} ({size / 1024 / 1024:.2f} MB)")
        return True
    except Exception as e:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except Exception:
            pass
        if log_callback:
            log_callback(f"❌ Ошибка склейки {output_path.name}: {e}")
        return False


# ---------- Batch pipeline ----------

async def _process_batch(batch, out_dir, voice, speed, max_attempts, log_callback, stop_event):
    merged_name = _merged_name(batch)
    merged_path = out_dir / merged_name

    if merged_path.exists() and merged_path.stat().st_size > 0:
        if log_callback:
            log_callback(f"⏩ Батч {batch['batch_num']} уже готов: {merged_name}")
        return True

    total = len(batch['paragraphs'])
    tmp_names = [_tmp_name(p, batch['batch_num']) for p in batch['paragraphs']]

    if log_callback:
        log_callback(f"🔄 Батч {batch['batch_num']}: {total} абзацев, "
                     f"глава: {batch['chapter'] or '—'}")

    for cycle in range(1, MAX_RETRIES + 1):
        if stop_event.is_set():
            return False

        missing = [
            (p, n) for p, n in zip(batch['paragraphs'], tmp_names)
            if not (out_dir / n).exists() or (out_dir / n).stat().st_size == 0
        ]
        if not missing:
            break

        if log_callback:
            log_callback(f"🔁 Цикл {cycle}/{MAX_RETRIES}: не хватает {len(missing)} tmp")

        for para, name in missing:
            if stop_event.is_set():
                return False
            await _gen_one(para['text'], voice, speed, out_dir, name, max_attempts, log_callback)

        if cycle < MAX_RETRIES:
            for _ in range(BASE_TIMEOUT):
                if stop_event.is_set():
                    return False
                await asyncio.sleep(1)

    missing_final = [
        n for n in tmp_names
        if not (out_dir / n).exists() or (out_dir / n).stat().st_size == 0
    ]
    if missing_final:
        if log_callback:
            log_callback(f"❌ Батч {batch['batch_num']}: "
                         f"{len(missing_final)} tmp отсутствуют после {MAX_RETRIES} циклов")
        return False

    tmp_paths = [out_dir / n for n in tmp_names]
    if log_callback:
        log_callback(f"🔗 Склейка {len(tmp_paths)} → {merged_name}")
    if not _merge_mp3(tmp_paths, merged_path, log_callback):
        return False

    for p in tmp_paths:
        try:
            p.unlink()
        except Exception:
            pass

    return True


# ---------- Entry point ----------

async def _async_generate(html_path, output_dir, voice, speed, start_from, batch_size, max_attempts,
                          log_callback, progress_callback, stop_event):
    try:
        with open(html_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        if log_callback:
            log_callback(f"❌ Ошибка чтения HTML: {e}")
        return False

    paragraphs = extract_paragraphs(content)
    if not paragraphs:
        if log_callback:
            log_callback("❌ Не найдено ни одного абзаца <p>")
        return False

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # --- ЧИТАЕМ СОСТОЯНИЕ ---
    state = _load_state(out_dir)
    state_next_para = state.get('next_para', 1)

    # Определяем, с какого абзаца реально начинать
    actual_start = max(start_from, state_next_para)

    if log_callback:
        if actual_start > 1:
            log_callback(f"🔍 Найдено состояние: продолжаем с абзаца {actual_start} (пропускаем готовое)")

    total_paras = len(paragraphs)
    if actual_start > total_paras:
        if log_callback:
            log_callback(f"❌ Начать с {actual_start} невозможно, всего абзацев: {total_paras}")
        return False

    # Отрезаем уже обработанные абзацы
    remaining_paragraphs = paragraphs[actual_start - 1:]

    # --- ИСПРАВЛЕНИЕ: ищем максимальный номер уже существующего файла ---
    max_existing_batch = _get_max_batch_num(out_dir)
    next_batch_num = max_existing_batch + 1

    # Собираем батчи начиная с нужного индекса и с правильного номера файла
    all_batches = _build_batches(
        remaining_paragraphs,
        batch_size,
        start_num=actual_start,
        start_batch_num=next_batch_num
    )
    total_to_run = len(all_batches)

    if log_callback:
        log_callback(f"📖 Всего абзацев: {total_paras}, осталось обработать: {len(remaining_paragraphs)}")
        log_callback(f"📁 Папка: {out_dir.absolute()}")

    processed = 0
    failed = []

    for batch in all_batches:
        if stop_event.is_set():
            if log_callback:
                log_callback("⏹ Остановлено пользователем")
            return False

        ok = await _process_batch(batch, out_dir, voice, speed, max_attempts, log_callback, stop_event)

        if ok:
            processed += 1
            # --- ОБНОВЛЯЕМ СОСТОЯНИЕ ---
            state['next_para'] = batch['paragraphs'][-1]['para_num'] + 1
            _save_state(out_dir, state)
        else:
            failed.append(batch['batch_num'])
            # Если батч не удался, прерываем цикл, чтобы состояние не перескочило
            break

        if progress_callback:
            progress_callback(processed, total_to_run)

    if failed:
        if log_callback:
            log_callback(f"⚠️ Не удалось обработать батчи: {failed}")
        return False

    if log_callback:
        log_callback(f"✅ Все {total_to_run} батчей обработаны")
    return True


def run_generation(html_path, output_dir, voice, speed, start_from, batch_size=10, max_attempts=10,
                   log_callback=None, progress_callback=None, stop_event=None):
    if stop_event is None:
        stop_event = threading.Event()

    async def _run():
        return await _async_generate(html_path, output_dir, voice, speed, start_from, batch_size, max_attempts,
                                     log_callback, progress_callback, stop_event)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_run())
    finally:
        loop.close()