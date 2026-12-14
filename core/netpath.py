# -*- coding: utf-8 -*-
"""netpath.py — запуск трекера с сетевой папки (UNC-путь \\\\server\\share\\...).

На некоторых файловых серверах Windows (SMB/DFS) Path.resolve() падает с
OSError, например WinError 59 «Непредвиденная сетевая ошибка»: Python просит
у сервера «настоящий» путь к папке, а сервер не отвечает. install() подменяет
Path.resolve на вариант с запасным путём: сначала обычный resolve(), при
OSError — абсолютный нормализованный путь без запроса к серверу.
На локальном диске поведение не меняется. Повторный вызов install() безопасен.
"""
import os
from pathlib import Path

_original_resolve = Path.resolve


def _safe_resolve(self, strict=False):
    try:
        return _original_resolve(self, strict=strict)
    except FileNotFoundError:
        raise
    except OSError:
        p = type(self)(os.path.normpath(os.path.abspath(self)))
        if strict and not p.exists():
            raise FileNotFoundError(str(p))
        return p


def install():
    if Path.resolve is not _safe_resolve:
        Path.resolve = _safe_resolve
