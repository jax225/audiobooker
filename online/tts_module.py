# tts_module.py
import asyncio
import os
import shutil
import threading
from pathlib import Path

import aiohttp
import edge_tts
from bs4 import BeautifulSoup, Comment


# ---------- Config ----------
MAX_RETRIES = 10                  # внешние циклы на батч
MAX_ATTEMPTS_PER_PARAGRAPH = 10   # попытки на один абзац
BASE_TIMEOUT = 30                # базовая пауза, сек

BATCH_SIZE = 10                  # абзацев в батче
TMP_PAD = 5                      # 00001
MERGED_PAD = 4                   # 0001


class NetworkError(Exception):
    pass


# ---------- HTML parsing ----------

def extract_paragraphs(html_content):
    """
    Возвращает [{'text', 'len', 'chapter'}, ...].
    Имя главы берётся из маркеров <!-- CHAPTER_START: ... --> / <!-- CHAPTER_END: ... -->.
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

def _build_batches(paragraphs):
    """
    Группирует абзацы в батчи по BATCH_SIZE, не пересекая границы глав.
    Возвращает список:
      {'batch_num', 'chapter', 'is_first_of_chapter', 'paragraphs': [...]}
    где paragraph = {'para_num', 'chapter', 'is_first_of_chapter', 'text'}
    """
    batches = []
    batch_num = 0
    para_num = 0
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

        # смена главы → закрываем предыдущий батч
        if is_first and current_batch:
            flush()

        para_num += 1
        current_batch.append({
            'para_num': para_num,
            'chapter': chapter,
            'is_first_of_chapter': is_first,
            'text': p['text'],
        })

        if len(current_batch) >= BATCH_SIZE:
            flush()

    flush()
    return batches


# ---------- Filenames ----------

def _tmp_name(para, batch_num):
    """00001_Глава_1_….mp3.tmp1 | 00002.mp3.tmp1"""
    num = str(para['para_num']).zfill(TMP_PAD)
    if para['is_first_of_chapter'] and para['chapter']:
        base = f"{num}_{para['chapter']}"
    else:
        base = num
    return f"{base}.mp3.tmp{batch_num}"


def _merged_name(batch):
    """0001_Глава_1_….mp3 | 0002.mp3"""
    num = str(batch['batch_num']).zfill(MERGED_PAD)
    if batch['is_first_of_chapter'] and batch['chapter']:
        base = f"{num}_{batch['chapter']}"
    else:
        base = num
    return f"{base}.mp3"


# ---------- Generation ----------

async def generate_with_retry(text, voice, speed, log_callback=None):
    for attempt in range(1, MAX_ATTEMPTS_PER_PARAGRAPH + 1):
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
            if attempt < MAX_ATTEMPTS_PER_PARAGRAPH:
                if log_callback:
                    log_callback(f"   ⚠️ попытка {attempt} не удалась: {e}")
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


async def _gen_one(text, voice, speed, out_dir, filename, log_callback=None):
    path = out_dir / filename
    if path.exists() and path.stat().st_size > 0:
        if log_callback:
            log_callback(f"⏩ {filename}")
        return True, path.stat().st_size

    if log_callback:
        log_callback(f"🎤 {filename}")

    ok, audio = await generate_with_retry(text, voice, speed, log_callback)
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
    """
    Байтовая склейка MP3 (edge-tts выдаёт однородный поток 24 kHz / 48 kbps / mono).
    Пишем во временный .merging и атомарно переименовываем.
    """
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

async def _process_batch(batch, out_dir, voice, speed, log_callback, stop_event):
    merged_name = _merged_name(batch)
    merged_path = out_dir / merged_name

    # уже готов — пропускаем целиком
    if merged_path.exists() and merged_path.stat().st_size > 0:
        if log_callback:
            log_callback(f"⏩ Батч {batch['batch_num']} уже готов: {merged_name}")
        return True

    total = len(batch['paragraphs'])
    tmp_names = [_tmp_name(p, batch['batch_num']) for p in batch['paragraphs']]

    if log_callback:
        log_callback(f"🔄 Батч {batch['batch_num']}: {total} абзацев, "
                     f"глава: {batch['chapter'] or '—'}")

    # 1) генерируем недостающие tmp (с внешними циклами на батч)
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
            await _gen_one(para['text'], voice, speed, out_dir, name, log_callback)

        if cycle < MAX_RETRIES:
            # пауза между циклами, но реагируем на стоп
            for _ in range(BASE_TIMEOUT):
                if stop_event.is_set():
                    return False
                await asyncio.sleep(1)

    # 2) жёсткая проверка ПЕРЕД склейкой
    missing_final = [
        n for n in tmp_names
        if not (out_dir / n).exists() or (out_dir / n).stat().st_size == 0
    ]
    if missing_final:
        if log_callback:
            log_callback(f"❌ Батч {batch['batch_num']}: "
                         f"{len(missing_final)} tmp отсутствуют после {MAX_RETRIES} циклов")
            for n in missing_final:
                log_callback(f"   • {n}")
        return False

    # 3) склейка
    tmp_paths = [out_dir / n for n in tmp_names]
    if log_callback:
        log_callback(f"🔗 Склейка {len(tmp_paths)} → {merged_name}")
    if not _merge_mp3(tmp_paths, merged_path, log_callback):
        return False

    # 4) чистим tmp (освобождаем ~10 МБ на батч)
    for p in tmp_paths:
        try:
            p.unlink()
        except Exception:
            pass

    return True


# ---------- Entry point ----------

async def _async_generate(html_path, output_dir, voice, speed, start_from,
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

    all_batches = _build_batches(paragraphs)
    total_batches = len(all_batches)
    total_paras = sum(len(b['paragraphs']) for b in all_batches)

    # start_from: «пропустить батчи, целиком лежащие до абзаца N»
    batches = [b for b in all_batches if b['paragraphs'][-1]['para_num'] >= start_from]
    total_to_run = len(batches)

    if total_to_run == 0:
        if log_callback:
            log_callback(f"❌ start_from={start_from} больше общего числа абзацев ({total_paras})")
        return False

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if log_callback:
        log_callback(f"📖 Абзацев: {total_paras}, батчей: {total_batches}, "
                     f"к обработке: {total_to_run} (с абзаца {start_from})")
        log_callback(f"📁 Папка: {out_dir.absolute()}")

    processed = 0
    failed = []

    for batch in batches:
        if stop_event.is_set():
            if log_callback:
                log_callback("⏹ Остановлено пользователем")
            return False

        ok = await _process_batch(batch, out_dir, voice, speed, log_callback, stop_event)
        if ok:
            processed += 1
        else:
            failed.append(batch['batch_num'])

        if progress_callback:
            progress_callback(processed, total_to_run)

    if failed:
        if log_callback:
            log_callback(f"⚠️ Не удалось обработать батчи: {failed}")
        return False

    if log_callback:
        log_callback(f"✅ Все {total_to_run} батчей обработаны")
    return True


def run_generation(html_path, output_dir, voice, speed, start_from,
                   log_callback=None, progress_callback=None, stop_event=None):
    """Синхронная обёртка для GUI. Сигнатура совместима с main_gui.py."""
    if stop_event is None:
        stop_event = threading.Event()

    async def _run():
        return await _async_generate(html_path, output_dir, voice, speed, start_from,
                                     log_callback, progress_callback, stop_event)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_run())
    finally:
        loop.close()