// 两个求解器由同一套构建流程编译。命名空间隔离各自的几何类型和模型参数。
#define PY_SSIZE_T_CLEAN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Python.h>
#include <climits>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <queue>
#include <utility>
#include <vector>

namespace nova {
#include "nova.hpp"
}
namespace zenith {
#include "zenith/zenith.hpp"
}

// 每个小局返回一个绑定独立状态的可调用对象。切换小局时，即使旧调用尚未结束，
// Python 也会持有它的引用直到返回，避免重置或释放另一局仍在使用的状态。
template <class World>
struct Round {
    static void destroy(PyObject *capsule) {
        delete static_cast<World *>(PyCapsule_GetPointer(capsule, nullptr));
    }

    static PyObject *act(PyObject *capsule, PyObject *values) {
        auto *world = static_cast<World *>(PyCapsule_GetPointer(capsule, nullptr));
        if (!world) return nullptr;
        if (!PyList_Check(values) || PyList_GET_SIZE(values) < 13 ||
            PyList_GET_SIZE(values) > INT_MAX) {
            return PyErr_Format(PyExc_ValueError, "大乱斗观测长度无效");
        }
        try {
            std::vector<double> row(PyList_GET_SIZE(values));
            for (size_t i = 0; i < row.size(); ++i) {
                PyObject *v = PyList_GET_ITEM(values, i);
                if (!PyFloat_Check(v) && !PyLong_Check(v))
                    return PyErr_Format(PyExc_TypeError, "观测字段必须为数值");
                row[i] = PyFloat_AsDouble(v);
                if (PyErr_Occurred()) return nullptr;
                if (!std::isfinite(row[i]) || std::abs(row[i]) > INT_MAX)
                    return PyErr_Format(PyExc_ValueError, "观测字段超出范围");
            }
            // 各段长度来自观测头，先核实边界再交给求解器按偏移解析。
            constexpr int widths[] = {4, 11, 7, 3, 2, 2};
            size_t size = 13;
            for (int i = 0; i < 6; ++i) {
                double count = row[7 + i];
                if (count < 0 || count != std::floor(count) || count > (row.size() - size) / widths[i])
                    return PyErr_Format(PyExc_ValueError, "观测分段长度无效");
                size += static_cast<size_t>(count) * widths[i];
            }
            if (size != row.size() || !world->read(row.data(), static_cast<int>(size)))
                return PyErr_Format(PyExc_ValueError, "大乱斗观测与决策接口不匹配");

            double out[4] = {};
            world->act(out);
            return Py_BuildValue("(iiii)", int(out[0]), int(out[1]), int(out[2]), int(out[3]));
        } catch (const std::bad_alloc &) {
            return PyErr_NoMemory();
        } catch (...) {
            return PyErr_Format(PyExc_RuntimeError, "大乱斗决策失败");
        }
    }

    static PyObject *create(PyObject *, PyObject *args) {
        int ticks = 15;
        if (!PyArg_ParseTuple(args, "|i", &ticks))
            return nullptr;
        if (ticks < 0)
            return PyErr_Format(PyExc_ValueError, "激光蓄力帧数必须非负");
        static PyMethodDef method = {"act", act, METH_O, nullptr};
        World *world;
        try {
            world = new World;
            world->chargeTicks = std::min(ticks, 54);
        } catch (...) {
            return PyErr_NoMemory();
        }
        PyObject *state = PyCapsule_New(world, nullptr, destroy);
        if (!state) {
            delete world;
            return nullptr;
        }
        PyObject *callback = PyCFunction_New(&method, state);
        Py_DECREF(state);
        return callback;
    }
};

static PyMethodDef methods[] = {
    {"nova", Round<nova::World>::create, METH_VARARGS, nullptr},
    {"zenith", Round<zenith::World>::create, METH_VARARGS, nullptr},
    {nullptr, nullptr, 0, nullptr}
};
static PyModuleDef module = {PyModuleDef_HEAD_INIT, "_ffa", nullptr, -1, methods};

PyMODINIT_FUNC PyInit__ffa() {
    return PyModule_Create(&module);
}
