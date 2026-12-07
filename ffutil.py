# -*- coding: utf-8 -*-
"""找 ffmpeg。找不到就返回 None，由调用方给出可读的报错。

查找顺序：环境变量 FFMPEG -> PATH -> 项目 bin/ -> 剪映自带。
剪映那一项不是「通用逻辑」，是中文 Windows 上最省事的一步：
装了剪映的人不必再单独下一个 ffmpeg。没有剪映就跳过，不会报错。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def find_ffmpeg() -> Path | None:
    env = os.environ.get("FFMPEG")
    if env and Path(env).exists():
        return Path(env)

    which = shutil.which("ffmpeg")
    if which:
        return Path(which)

    local = ROOT / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local.exists():
        return local

    # 剪映自带（版本号目录会变，取排序最大的那个）
    for base in (Path("D:/JianyingPro"), Path("C:/JianyingPro"),
                 Path("D:/Program Files/JianyingPro")):
        if not base.exists():
            continue
        try:
            versions = sorted([p for p in base.iterdir() if p.is_dir()])
        except OSError:
            continue
        for v in reversed(versions):
            exe = v / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            if exe.exists():
                return exe
    return None


def require_ffmpeg() -> Path:
    p = find_ffmpeg()
    if p is None:
        raise SystemExit(
            "找不到 ffmpeg。三种办法任选：\n"
            "  1) 把 ffmpeg 放进 PATH\n"
            "  2) 设环境变量 FFMPEG 指向可执行文件\n"
            "  3) 放到本项目的 bin/ 目录下"
        )
    return p
