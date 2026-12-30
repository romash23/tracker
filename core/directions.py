"""Направления задач (p59): К, Р, КР, РК или пусто.

Хранение в tasks.task_type: 'корпоративная' (К), 'розничная' (Р), 'КР', 'РК' (первая буква — лидирующее
направление), '' (не указано). Правила:
  * пусто — задача не даёт нагрузки (включая ручные правки);
  * КР/РК — коэффициент руководителя и разнесение нагрузки по лидирующему направлению (первая буква);
  * в разрезах по направлениям (рейтинг, фильтр карты) КР/РК учитываются по 1/2 в К и в Р;
  * карманы для КР/РК — из обоих направлений.
"""
import re

CORP, RETAIL, KR, RK = 'корпоративная', 'розничная', 'КР', 'РК'
TASK_TYPES = [RETAIL, CORP, KR, RK]
SHORT = {CORP: 'К', RETAIL: 'Р', KR: 'КР', RK: 'РК'}
LABEL = {CORP: 'Корпоративное', RETAIL: 'Розничное', KR: 'КР (лидер — корпоративное)',
         RK: 'РК (лидер — розничное)'}


def norm_task_type(v):
    """Любое написание направления -> каноническое значение task_type ('' если пусто/не распознано)."""
    s = re.sub(r'[\s/\\,;+\-]+', '', str(v or '').strip().lower()).replace('k', 'к').replace('p', 'р')
    if not s:
        return ''
    if s in ('кр', 'корпрозн', 'корпоративнаярозничная'):
        return KR
    if s in ('рк', 'рознкорп', 'розничнаякорпоративная'):
        return RK
    if s.startswith('к'):
        return CORP
    if s.startswith('р'):
        return RETAIL
    return ''


def is_valid(v):
    return v == '' or v in TASK_TYPES


def lead_dir(tt):
    """Лидирующее направление: 'корпоративная' | 'розничная' | ''."""
    tt = tt or ''
    if tt == KR:
        return CORP
    if tt == RK:
        return RETAIL
    return tt if tt in (CORP, RETAIL) else ''


def dirs_of(tt):
    """Направления, к которым относится задача (карманы, фильтры)."""
    tt = tt or ''
    if tt == KR:
        return (CORP, RETAIL)
    if tt == RK:
        return (RETAIL, CORP)
    return (tt,) if tt in (CORP, RETAIL) else ()


def share(tt, direction):
    """Доля задачи в направлении ('корпоративная'/'розничная' или 'corp'/'retail'): 1, 1/2 или 0."""
    d = {'corp': CORP, 'retail': RETAIL}.get(direction, direction)
    ds = dirs_of(tt)
    if d not in ds:
        return 0.0
    return 1.0 / len(ds)


def short(tt):
    return SHORT.get(tt or '', '')


def has_load(tt):
    return bool(lead_dir(tt))
