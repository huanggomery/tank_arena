from __future__ import annotations

import sys
from pathlib import Path
from setuptools import Extension, setup

if sys.platform == "win32":
    extra_compile_args = ["/O2", "/std:c++17"]
else:
    extra_compile_args = ["-O3", "-std=c++17", "-fvisibility=hidden"]

# 依赖头文件中的策略和模型参数更新时，也需要重新编译大乱斗扩展。
native = Path("backend/tank_arena/bots/native")
ext_modules = [
    Extension(
        name="tank_arena.bots._ffa",
        sources=[str(native / "ffa.cpp")],
        depends=sorted(str(p) for p in native.rglob("*.hpp")),
        language="c++",
        extra_compile_args=extra_compile_args,
    ),
    Extension(
        name="tank_arena.sdk._physics_cpp",
        sources=["backend/tank_arena/sdk/_physics_cpp.cpp"],
        language="c++",
        extra_compile_args=extra_compile_args,
    ),
]

setup(ext_modules=ext_modules)
