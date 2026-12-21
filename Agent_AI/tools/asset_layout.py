"""Agent 폴더 안에서 레퍼런스와 확정 원본을 찾는다."""
from pathlib import Path
import unicodedata


def named_child(parent, name):
    parent=Path(parent)
    candidates=[p for p in parent.iterdir() if unicodedata.normalize('NFC',p.name)==name] if parent.is_dir() else []
    if len(candidates)>1:raise ValueError('이름이 같은 폴더가 여러 개입니다: '+name)
    return candidates[0] if candidates else parent/name


def reference_library(root):
    return named_child(root,'생물레퍼런스이미지')


def confirmed_sources(root):
    base=Path(root).resolve()/'확정생물'
    if not base.is_dir():return []
    return sorted((p for p in base.iterdir() if p.is_dir() and not p.is_symlink()
                   and not p.name.startswith('.') and (p/'원본').is_dir() and not (p/'원본').is_symlink()),key=lambda p:p.name)
