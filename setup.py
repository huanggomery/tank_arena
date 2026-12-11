from __future__ import annotations

import sys
from setuptools import Extension, setup

if sys.platform == "win32":
    extra_compile_args = ["/O2", "/std:c++17"]
else:
    extra_compile_args = ["-O3", "-std=c++17", "-fvisibility=hidden"]

ext_modules = [
    Extension(
        name="tank_arena.sdk._physics_cpp",
        sources=["backend/tank_arena/sdk/_physics_cpp.cpp"],
        language="c++",
        extra_compile_args=extra_compile_args,
    ),
]

setup(ext_modules=ext_modules)
