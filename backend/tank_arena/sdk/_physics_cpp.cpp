#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <string>
#include <utility>
#include <vector>

namespace {

constexpr double EPS = 1e-9;
constexpr double U_EPS = 1e-9;
constexpr double T_TIE_EPS = 1e-6;
constexpr double RAY_NUDGE = 1e-4;
constexpr double COLLINEAR_TOL = 1e-6;
constexpr double AABB_MARGIN = 1e-5;
constexpr double TAU = 6.283185307179586476925286766559;

// Cached interned attribute names
static PyObject* k_x1 = nullptr;
static PyObject* k_y1 = nullptr;
static PyObject* k_x2 = nullptr;
static PyObject* k_y2 = nullptr;
static PyObject* k_target_id = nullptr;
static PyObject* k_x = nullptr;
static PyObject* k_y = nullptr;
static PyObject* k_radius = nullptr;

// Registered result dataclass constructors (injected by tank_arena.sdk.physics)
static PyObject* k_BulletStepResult = nullptr;
static PyObject* k_MuzzleSpawnResult = nullptr;
static PyObject* k_LaserTargetHit = nullptr;
static PyObject* k_LaserTraceResult = nullptr;

struct WallSeg {
    double x1;
    double y1;
    double x2;
    double y2;
    double wx;
    double wy;
    double len_sq;
    double inv_len_sq;
    double len;
    double min_x;
    double max_x;
    double min_y;
    double max_y;

    static WallSeg make(double ax, double ay, double bx, double by) {
        WallSeg w;
        w.x1 = ax;
        w.y1 = ay;
        w.x2 = bx;
        w.y2 = by;
        w.wx = bx - ax;
        w.wy = by - ay;
        w.len_sq = w.wx * w.wx + w.wy * w.wy;
        w.inv_len_sq = (w.len_sq > EPS) ? (1.0 / w.len_sq) : 0.0;
        w.len = std::sqrt(w.len_sq);
        w.min_x = (ax < bx) ? ax : bx;
        w.max_x = (ax > bx) ? ax : bx;
        w.min_y = (ay < by) ? ay : by;
        w.max_y = (ay > by) ? ay : by;
        return w;
    }
};

struct TargetCircle {
    PyObject* py_id;  // borrowed reference valid for duration of call
    std::string id;
    double x;
    double y;
    double radius;
};

struct CompiledWallsObject {
    PyObject_HEAD
    std::vector<WallSeg>* walls;
};

static void CompiledWalls_dealloc(CompiledWallsObject* self) {
    delete self->walls;
    self->walls = nullptr;
    Py_TYPE(self)->tp_free(reinterpret_cast<PyObject*>(self));
}

static Py_ssize_t CompiledWalls_length(CompiledWallsObject* self) {
    if (!self->walls) return 0;
    return static_cast<Py_ssize_t>(self->walls->size());
}

static PySequenceMethods CompiledWalls_as_sequence = {
    reinterpret_cast<lenfunc>(CompiledWalls_length),  // sq_length
    nullptr,                                          // sq_concat
    nullptr,                                          // sq_repeat
    nullptr,                                          // sq_item
    nullptr,                                          // was_sq_slice
    nullptr,                                          // sq_ass_item
    nullptr,                                          // was_sq_ass_slice
    nullptr,                                          // sq_contains
    nullptr,                                          // sq_inplace_concat
    nullptr,                                          // sq_inplace_repeat
};

static PyTypeObject CompiledWallsType = {
    PyVarObject_HEAD_INIT(nullptr, 0)
    "tank_arena.sdk._physics_cpp.CompiledWalls",  // tp_name
    sizeof(CompiledWallsObject),                  // tp_basicsize
    0,                                            // tp_itemsize
    reinterpret_cast<destructor>(CompiledWalls_dealloc),  // tp_dealloc
    0,                                            // tp_vectorcall_offset
    nullptr,                                      // tp_getattr
    nullptr,                                      // tp_setattr
    nullptr,                                      // tp_as_async
    nullptr,                                      // tp_repr
    nullptr,                                      // tp_as_number
    &CompiledWalls_as_sequence,                   // tp_as_sequence
    nullptr,                                      // tp_as_mapping
    nullptr,                                      // tp_hash
    nullptr,                                      // tp_call
    nullptr,                                      // tp_str
    nullptr,                                      // tp_getattro
    nullptr,                                      // tp_setattro
    nullptr,                                      // tp_as_buffer
    Py_TPFLAGS_DEFAULT,                           // tp_flags
    "Opaque pre-compiled wall segments for fast C++ physics queries.",  // tp_doc
};

inline bool get_double_attr(PyObject* obj, PyObject* attr, double& out) {
    PyObject* val = PyObject_GetAttr(obj, attr);
    if (!val) return false;
    out = PyFloat_AsDouble(val);
    Py_DECREF(val);
    return !(out == -1.0 && PyErr_Occurred());
}

bool extract_walls_into(PyObject* walls_obj, std::vector<WallSeg>& out) {
    if (Py_IS_TYPE(walls_obj, &CompiledWallsType)) {
        auto* cw = reinterpret_cast<CompiledWallsObject*>(walls_obj);
        if (cw->walls) {
            out = *(cw->walls);
        } else {
            out.clear();
        }
        return true;
    }

    PyObject* seq = PySequence_Fast(walls_obj, "walls must be a sequence or CompiledWalls");
    if (!seq) return false;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    PyObject** items = PySequence_Fast_ITEMS(seq);
    out.clear();
    out.reserve(static_cast<std::size_t>(n));
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* w = items[i];
        double x1, y1, x2, y2;
        if (!get_double_attr(w, k_x1, x1) || !get_double_attr(w, k_y1, y1) ||
            !get_double_attr(w, k_x2, x2) || !get_double_attr(w, k_y2, y2)) {
            Py_DECREF(seq);
            return false;
        }
        out.push_back(WallSeg::make(x1, y1, x2, y2));
    }
    Py_DECREF(seq);
    return true;
}

struct TupleWallCacheEntry {
    PyObject* key = nullptr;  // strong ref to exact PyTupleObject
    std::vector<WallSeg> walls;
};

constexpr std::size_t TUPLE_WALL_CACHE_SIZE = 4;
static TupleWallCacheEntry g_tuple_wall_cache[TUPLE_WALL_CACHE_SIZE];
static std::size_t g_tuple_wall_cache_next = 0;

struct WallViewRef {
    const std::vector<WallSeg>* ptr = nullptr;
    std::vector<WallSeg> owned;

    bool bind(PyObject* walls_obj) {
        if (Py_IS_TYPE(walls_obj, &CompiledWallsType)) {
            auto* cw = reinterpret_cast<CompiledWallsObject*>(walls_obj);
            ptr = cw->walls;
            return true;
        }
        if (PyTuple_CheckExact(walls_obj)) {
            for (std::size_t i = 0; i < TUPLE_WALL_CACHE_SIZE; ++i) {
                if (g_tuple_wall_cache[i].key == walls_obj) {
                    ptr = &g_tuple_wall_cache[i].walls;
                    return true;
                }
            }
            std::vector<WallSeg> parsed;
            if (!extract_walls_into(walls_obj, parsed)) return false;
            std::size_t slot = g_tuple_wall_cache_next;
            g_tuple_wall_cache_next = (g_tuple_wall_cache_next + 1) % TUPLE_WALL_CACHE_SIZE;
            Py_XDECREF(g_tuple_wall_cache[slot].key);
            Py_INCREF(walls_obj);
            g_tuple_wall_cache[slot].key = walls_obj;
            g_tuple_wall_cache[slot].walls = std::move(parsed);
            ptr = &g_tuple_wall_cache[slot].walls;
            return true;
        }
        if (!extract_walls_into(walls_obj, owned)) return false;
        ptr = &owned;
        return true;
    }
};

struct TargetListHolder {
    PyObject* seq = nullptr;
    std::vector<TargetCircle> items;

    ~TargetListHolder() { Py_XDECREF(seq); }

    bool bind(PyObject* targets_obj) {
        if (!targets_obj || targets_obj == Py_None) {
            return true;
        }
        seq = PySequence_Fast(targets_obj, "targets/obstacles must be a sequence");
        if (!seq) return false;
        const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
        PyObject** raw = PySequence_Fast_ITEMS(seq);
        items.reserve(static_cast<std::size_t>(n));
        for (Py_ssize_t i = 0; i < n; ++i) {
            PyObject* t = raw[i];
            PyObject* tid_obj = PyObject_GetAttr(t, k_target_id);
            if (!tid_obj) return false;
            Py_ssize_t tid_len = 0;
            const char* tid_cstr = PyUnicode_AsUTF8AndSize(tid_obj, &tid_len);
            if (!tid_cstr) {
                Py_DECREF(tid_obj);
                return false;
            }
            std::string tid(tid_cstr, static_cast<std::size_t>(tid_len));
            // Keep borrowed ref? No, tid_obj might be newly allocated if property;
            // store owned ref? Simpler: we only need py_id if target_filter is used,
            // and PyObject_GetAttr returns a new ref so we shouldn't leak it.
            // Let's DECREF tid_obj and recreate/intern only on hit, OR store PyObject* owned.
            Py_DECREF(tid_obj);

            double tx, ty, tr;
            if (!get_double_attr(t, k_x, tx) || !get_double_attr(t, k_y, ty) ||
                !get_double_attr(t, k_radius, tr)) {
                return false;
            }
            items.push_back(TargetCircle{nullptr, std::move(tid), tx, ty, tr});
        }
        return true;
    }
};

inline double wrap_angle(double a) {
    double r = std::fmod(a, TAU);
    if (r < 0.0) r += TAU;
    if (r >= TAU) r -= TAU;
    return r;
}

inline double clamp01(double v) {
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

inline void closest_point_on_segment_impl(
    double px, double py, const WallSeg& w, double& cx, double& cy
) {
    if (w.len_sq <= EPS) {
        cx = w.x1;
        cy = w.y1;
        return;
    }
    double s = ((px - w.x1) * w.wx + (py - w.y1) * w.wy) * w.inv_len_sq;
    s = clamp01(s);
    cx = w.x1 + s * w.wx;
    cy = w.y1 + s * w.wy;
}

inline bool segment_intersection_impl(
    double ax, double ay, double dx, double dy,
    const WallSeg& w, double t_min,
    double& out_t, double& out_u
) {
    const double denom = dx * w.wy - dy * w.wx;
    if (std::fabs(denom) <= EPS) return false;
    const double qpx = w.x1 - ax;
    const double qpy = w.y1 - ay;
    const double t = (qpx * w.wy - qpy * w.wx) / denom;
    const double u = (qpx * dy - qpy * dx) / denom;
    if ((t_min - EPS) <= t && t <= (1.0 + EPS) && (-U_EPS) <= u && u <= (1.0 + U_EPS)) {
        out_t = clamp01(t);
        out_u = clamp01(u);
        return true;
    }
    return false;
}

inline bool segment_circle_intersection_impl(
    double ax, double ay, double dx, double dy,
    double cx, double cy, double radius,
    double& out_t
) {
    const double fx = ax - cx;
    const double fy = ay - cy;
    const double a = dx * dx + dy * dy;
    const double c = fx * fx + fy * fy - radius * radius;
    if (c <= 0.0) {
        out_t = 0.0;
        return true;
    }
    if (a <= EPS) return false;
    const double b = 2.0 * (fx * dx + fy * dy);
    const double disc = b * b - 4.0 * a * c;
    if (disc < 0.0) return false;
    const double t = (-b - std::sqrt(disc)) / (2.0 * a);
    if (0.0 <= t && t <= 1.0) {
        out_t = t;
        return true;
    }
    return false;
}

bool segment_blocked_by_wall_impl(
    double x1, double y1, double x2, double y2,
    const std::vector<WallSeg>& walls
) {
    const double dx = x2 - x1;
    const double dy = y2 - y1;
    if (dx * dx + dy * dy <= EPS * EPS) return false;
    const double s_min_x = ((x1 < x2) ? x1 : x2) - AABB_MARGIN;
    const double s_max_x = ((x1 > x2) ? x1 : x2) + AABB_MARGIN;
    const double s_min_y = ((y1 < y2) ? y1 : y2) - AABB_MARGIN;
    const double s_max_y = ((y1 > y2) ? y1 : y2) + AABB_MARGIN;

    for (const auto& w : walls) {
        if (w.max_x < s_min_x || w.min_x > s_max_x || w.max_y < s_min_y || w.min_y > s_max_y) {
            continue;
        }
        double t_hit, u_hit;
        if (segment_intersection_impl(x1, y1, dx, dy, w, 0.0, t_hit, u_hit)) {
            if (0.0 <= t_hit && t_hit < 1.0 - EPS) {
                return true;
            }
        }
    }
    return false;
}

inline bool wall_outward_normal_impl(
    const WallSeg& w, double vx, double vy, double& nx, double& ny
) {
    if (w.len <= EPS) return false;
    nx = -w.wy / w.len;
    ny = w.wx / w.len;
    if (vx * nx + vy * ny > 0.0) {
        nx = -nx;
        ny = -ny;
    }
    return true;
}

struct Barrier {
    double px, py;
    double nx, ny;
};

bool find_flat_barrier_for_wall_impl(
    const WallSeg& w_cand,
    double hx, double hy,
    double vx, double vy,
    const std::vector<WallSeg>& walls,
    Barrier& out
) {
    if (w_cand.len <= EPS) return false;
    const double tx = w_cand.wx / w_cand.len;
    const double ty = w_cand.wy / w_cand.len;
    double nfx, nfy;
    if (!wall_outward_normal_impl(w_cand, vx, vy, nfx, nfy)) return false;
    if (vx * nfx + vy * nfy >= 0.0) return false;

    const double s_hit = (hx - w_cand.x1) * tx + (hy - w_cand.y1) * ty;
    const double px = w_cand.x1 + s_hit * tx;
    const double py = w_cand.y1 + s_hit * ty;

    std::vector<std::pair<double, double>> intervals;
    intervals.reserve(8);
    for (const auto& w : walls) {
        if (w.len_sq <= EPS * EPS) continue;
        const double d1 = std::fabs((w.x1 - px) * nfx + (w.y1 - py) * nfy);
        const double d2 = std::fabs((w.x2 - px) * nfx + (w.y2 - py) * nfy);
        if (d1 <= COLLINEAR_TOL && d2 <= COLLINEAR_TOL) {
            const double s1 = (w.x1 - px) * tx + (w.y1 - py) * ty;
            const double s2 = (w.x2 - px) * tx + (w.y2 - py) * ty;
            intervals.emplace_back(std::min(s1, s2), std::max(s1, s2));
        }
    }

    bool has_cov = false;
    double cov_min = 0.0;
    double cov_max = 0.0;
    for (const auto& iv : intervals) {
        if (iv.first <= COLLINEAR_TOL && iv.second >= -COLLINEAR_TOL) {
            if (!has_cov) {
                cov_min = iv.first;
                cov_max = iv.second;
                has_cov = true;
            } else {
                if (iv.first < cov_min) cov_min = iv.first;
                if (iv.second > cov_max) cov_max = iv.second;
            }
        }
    }
    if (!has_cov) return false;

    bool changed = true;
    while (changed) {
        changed = false;
        for (const auto& iv : intervals) {
            if (iv.first <= cov_max + COLLINEAR_TOL && iv.second >= cov_min - COLLINEAR_TOL) {
                const double new_min = std::min(cov_min, iv.first);
                const double new_max = std::max(cov_max, iv.second);
                if (new_min < cov_min - EPS || new_max > cov_max + EPS) {
                    cov_min = new_min;
                    cov_max = new_max;
                    changed = true;
                }
            }
        }
    }

    if (cov_min < -EPS && cov_max > EPS) {
        out = Barrier{px, py, nfx, nfy};
        return true;
    }
    return false;
}

struct WallHitResult {
    bool hit = false;
    double min_t = 0.0;
    double hx = 0.0;
    double hy = 0.0;
    std::vector<int> tied_indices;
    double nvx = 0.0;
    double nvy = 0.0;
    double pnx = 0.0;
    double pny = 0.0;
};

inline bool contains_idx(const std::vector<int>& vec, int idx) {
    for (int v : vec) {
        if (v == idx) return true;
    }
    return false;
}

WallHitResult find_earliest_wall_hits_impl(
    double ox, double oy, double dx, double dy,
    double vx, double vy,
    const std::vector<WallSeg>& walls,
    const std::vector<int>& last_hit_wall_indices
) {
    WallHitResult out;
    const double s_min_x = std::min(ox, ox + dx) - AABB_MARGIN;
    const double s_max_x = std::max(ox, ox + dx) + AABB_MARGIN;
    const double s_min_y = std::min(oy, oy + dy) - AABB_MARGIN;
    const double s_max_y = std::max(oy, oy + dy) + AABB_MARGIN;

    struct RawHit {
        double t;
        int idx;
    };
    std::vector<RawHit> hits;
    hits.reserve(8);
    double min_t = 2.0;

    const int n = static_cast<int>(walls.size());
    for (int idx = 0; idx < n; ++idx) {
        const auto& w = walls[idx];
        if (w.max_x < s_min_x || w.min_x > s_max_x || w.max_y < s_min_y || w.min_y > s_max_y) {
            continue;
        }
        const double t_min = contains_idx(last_hit_wall_indices, idx) ? 1e-6 : 0.0;
        double t_hit, u_hit;
        if (segment_intersection_impl(ox, oy, dx, dy, w, t_min, t_hit, u_hit)) {
            hits.push_back(RawHit{t_hit, idx});
            if (t_hit < min_t) min_t = t_hit;
        }
    }

    if (hits.empty()) return out;

    std::vector<int> tied;
    tied.reserve(hits.size());
    for (const auto& h : hits) {
        if (h.t - min_t <= T_TIE_EPS) {
            tied.push_back(h.idx);
        }
    }

    const double hx = ox + min_t * dx;
    const double hy = oy + min_t * dy;

    if (tied.size() > 1) {
        std::vector<Barrier> barriers;
        for (int idx : tied) {
            Barrier b;
            if (find_flat_barrier_for_wall_impl(walls[idx], hx, hy, vx, vy, walls, b)) {
                barriers.push_back(b);
            }
        }
        if (!barriers.empty()) {
            std::vector<int> filtered;
            filtered.reserve(tied.size());
            for (int idx : tied) {
                const auto& w = walls[idx];
                bool occluded = false;
                for (const auto& b : barriers) {
                    const double d1 = (w.x1 - b.px) * b.nx + (w.y1 - b.py) * b.ny;
                    const double d2 = (w.x2 - b.px) * b.nx + (w.y2 - b.py) * b.ny;
                    if (std::min(d1, d2) < -EPS && std::max(d1, d2) <= EPS) {
                        occluded = true;
                        break;
                    }
                }
                if (!occluded) filtered.push_back(idx);
            }
            if (!filtered.empty()) {
                tied = std::move(filtered);
            }
        }
    }

    std::vector<std::pair<double, double>> unique_normals;
    unique_normals.reserve(tied.size());
    for (int idx : tied) {
        double nx, ny;
        if (!wall_outward_normal_impl(walls[idx], vx, vy, nx, ny)) continue;
        bool dup = false;
        for (const auto& un : unique_normals) {
            if (nx * un.first + ny * un.second > 1.0 - 1e-5) {
                dup = true;
                break;
            }
        }
        if (!dup) unique_normals.emplace_back(nx, ny);
    }

    double nvx = vx;
    double nvy = vy;
    for (const auto& un : unique_normals) {
        const double dot = nvx * un.first + nvy * un.second;
        if (dot < 0.0) {
            nvx -= 2.0 * dot * un.first;
            nvy -= 2.0 * dot * un.second;
        }
    }

    double px_n = 0.0;
    double py_n = 0.0;
    for (const auto& un : unique_normals) {
        px_n += un.first;
        py_n += un.second;
    }
    const double p_len = std::hypot(px_n, py_n);
    double pnx = 0.0;
    double pny = 0.0;
    if (p_len > EPS) {
        pnx = px_n / p_len;
        pny = py_n / p_len;
    } else {
        const double v_len = std::hypot(nvx, nvy);
        if (v_len > EPS) {
            pnx = nvx / v_len;
            pny = nvy / v_len;
        }
    }

    out.hit = true;
    out.min_t = min_t;
    out.hx = hx;
    out.hy = hy;
    out.tied_indices = std::move(tied);
    out.nvx = nvx;
    out.nvy = nvy;
    out.pnx = pnx;
    out.pny = pny;
    return out;
}

struct TargetHitResult {
    bool hit = false;
    bool error = false;
    double t = 0.0;
    std::string target_id;
    double hx = 0.0;
    double hy = 0.0;
};

TargetHitResult find_earliest_target_hit_impl(
    double ox, double oy, double dx, double dy,
    const std::vector<TargetCircle>& targets,
    const std::vector<WallSeg>& walls,
    double extra_radius,
    int bounces_so_far,
    double elapsed_in_step,
    PyObject* target_filter,
    double substep_dt
) {
    TargetHitResult out;
    for (const auto& target : targets) {
        const double hit_radius = target.radius + extra_radius;
        double t_hit = 0.0;
        if (!segment_circle_intersection_impl(ox, oy, dx, dy, target.x, target.y, hit_radius, t_hit)) {
            continue;
        }
        const double hit_time = elapsed_in_step + t_hit * substep_dt;
        if (target_filter && target_filter != Py_None) {
            PyObject* py_tid = PyUnicode_FromStringAndSize(
                target.id.data(), static_cast<Py_ssize_t>(target.id.size())
            );
            if (!py_tid) {
                out.error = true;
                return out;
            }
            PyObject* res = PyObject_CallFunction(
                target_filter, "Oid", py_tid, bounces_so_far, hit_time
            );
            Py_DECREF(py_tid);
            if (!res) {
                out.error = true;
                return out;
            }
            const int truth = PyObject_IsTrue(res);
            Py_DECREF(res);
            if (truth < 0) {
                out.error = true;
                return out;
            }
            if (!truth) continue;
        }

        const double hx = ox + t_hit * dx;
        const double hy = oy + t_hit * dy;
        if (segment_blocked_by_wall_impl(hx, hy, target.x, target.y, walls)) {
            continue;
        }
        if (!out.hit || t_hit < out.t ||
            (std::fabs(t_hit - out.t) <= EPS && target.id < out.target_id)) {
            out.hit = true;
            out.t = t_hit;
            out.target_id = target.id;
            out.hx = hx;
            out.hy = hy;
        }
    }
    return out;
}

double advance_tank_speed_impl(
    double current_speed,
    int move,
    double forward_speed,
    double backward_speed,
    double acceleration,
    double deceleration,
    double dt
) {
    const int move_i = std::max(-1, std::min(1, move));
    const double target = (move_i > 0) ? forward_speed : ((move_i < 0) ? -backward_speed : 0.0);
    if (acceleration <= 0.0 || deceleration <= 0.0 || dt <= 0.0) {
        return target;
    }

    const double v = current_speed;
    if (target == 0.0) {
        const double dv = deceleration * dt;
        if (std::fabs(v) <= dv) return 0.0;
        return v - std::copysign(dv, v);
    }

    if (v == 0.0 || (v * target) > 0.0) {
        const double rate = (std::fabs(target) > std::fabs(v)) ? acceleration : deceleration;
        const double delta = target - v;
        const double step = rate * dt;
        if (std::fabs(delta) <= step) return target;
        return v + std::copysign(step, delta);
    }

    const double t_zero = std::fabs(v) / deceleration;
    if (dt <= t_zero) {
        return v - std::copysign(deceleration * dt, v);
    }
    const double rem_dt = dt - t_zero;
    const double accel_step = acceleration * rem_dt;
    if (accel_step >= std::fabs(target)) return target;
    return std::copysign(accel_step, target);
}

void resolve_circle_walls_impl(
    double x, double y,
    double prev_x, double prev_y,
    double radius,
    const std::vector<WallSeg>& walls,
    double arena_width, double arena_height,
    int passes,
    const std::vector<TargetCircle>& obstacles,
    double& out_x, double& out_y
) {
    double nx = x;
    double ny = y;
    const double r_sq = radius * radius;
    const int n_passes = std::max(1, passes);

    for (int p = 0; p < n_passes; ++p) {
        for (const auto& obs : obstacles) {
            const double min_dist = radius + obs.radius;
            const double dx = nx - obs.x;
            const double dy = ny - obs.y;
            const double dist_sq = dx * dx + dy * dy;
            if (dist_sq < min_dist * min_dist) {
                if (dist_sq > EPS * EPS) {
                    const double dist = std::sqrt(dist_sq);
                    const double push = min_dist - dist;
                    nx += (dx / dist) * push;
                    ny += (dy / dist) * push;
                } else {
                    const double pdx = prev_x - obs.x;
                    const double pdy = prev_y - obs.y;
                    const double pdist = std::hypot(pdx, pdy);
                    if (pdist > EPS) {
                        nx = obs.x + (pdx / pdist) * min_dist;
                        ny = obs.y + (pdy / pdist) * min_dist;
                    } else {
                        nx = obs.x + min_dist;
                        ny = obs.y;
                    }
                }
            }
        }

        for (const auto& w : walls) {
            if (nx + radius < w.min_x || nx - radius > w.max_x ||
                ny + radius < w.min_y || ny - radius > w.max_y) {
                continue;
            }
            double cx, cy;
            closest_point_on_segment_impl(nx, ny, w, cx, cy);
            const double dx = nx - cx;
            const double dy = ny - cy;
            const double dist_sq = dx * dx + dy * dy;
            if (dist_sq < r_sq) {
                if (dist_sq > EPS * EPS) {
                    const double dist = std::sqrt(dist_sq);
                    const double push = radius - dist;
                    nx += (dx / dist) * push;
                    ny += (dy / dist) * push;
                } else {
                    double unx, uny;
                    if (w.len > EPS) {
                        unx = -w.wy / w.len;
                        uny = w.wx / w.len;
                    } else {
                        unx = 1.0;
                        uny = 0.0;
                    }
                    if ((prev_x - cx) * unx + (prev_y - cy) * uny < -EPS) {
                        unx = -unx;
                        uny = -uny;
                    }
                    nx = cx + unx * radius;
                    ny = cy + uny * radius;
                }
            }
        }

        nx = std::max(radius, std::min(arena_width - radius, nx));
        ny = std::max(radius, std::min(arena_height - radius, ny));
    }

    if (!obstacles.empty()) {
        for (const auto& obs : obstacles) {
            const double min_dist = radius + obs.radius;
            const double thresh = std::max(0.0, min_dist - 1e-4);
            const double ndx = nx - obs.x;
            const double ndy = ny - obs.y;
            const double new_dist_sq = ndx * ndx + ndy * ndy;
            if (new_dist_sq < thresh * thresh) {
                const double pdx = prev_x - obs.x;
                const double pdy = prev_y - obs.y;
                const double prev_dist_sq = pdx * pdx + pdy * pdy;
                if (prev_dist_sq >= thresh * thresh || new_dist_sq < prev_dist_sq) {
                    out_x = prev_x;
                    out_y = prev_y;
                    return;
                }
            }
        }
    }

    out_x = nx;
    out_y = ny;
}

// -----------------------------------------------------------------------------
// Python C-API bindings
// -----------------------------------------------------------------------------

static PyObject* py_register_result_types(PyObject* /*self*/, PyObject* args) {
    PyObject* bullet_cls = nullptr;
    PyObject* muzzle_cls = nullptr;
    PyObject* laser_hit_cls = nullptr;
    PyObject* laser_res_cls = nullptr;
    if (!PyArg_ParseTuple(args, "OOOO", &bullet_cls, &muzzle_cls, &laser_hit_cls, &laser_res_cls)) {
        return nullptr;
    }
    Py_XINCREF(bullet_cls);
    Py_XDECREF(k_BulletStepResult);
    k_BulletStepResult = bullet_cls;

    Py_XINCREF(muzzle_cls);
    Py_XDECREF(k_MuzzleSpawnResult);
    k_MuzzleSpawnResult = muzzle_cls;

    Py_XINCREF(laser_hit_cls);
    Py_XDECREF(k_LaserTargetHit);
    k_LaserTargetHit = laser_hit_cls;

    Py_XINCREF(laser_res_cls);
    Py_XDECREF(k_LaserTraceResult);
    k_LaserTraceResult = laser_res_cls;

    Py_RETURN_NONE;
}

static PyObject* py_compile_walls(PyObject* /*self*/, PyObject* arg) {
    if (Py_IS_TYPE(arg, &CompiledWallsType)) {
        Py_INCREF(arg);
        return arg;
    }
    auto* obj = PyObject_New(CompiledWallsObject, &CompiledWallsType);
    if (!obj) return nullptr;
    obj->walls = new std::vector<WallSeg>();
    if (!extract_walls_into(arg, *(obj->walls))) {
        Py_DECREF(obj);
        return nullptr;
    }
    return reinterpret_cast<PyObject*>(obj);
}

static PyObject* py_world_to_cell(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x"),
        const_cast<char*>("y"),
        const_cast<char*>("cols"),
        const_cast<char*>("rows"),
        const_cast<char*>("cell_size"),
        nullptr
    };
    double x, y, cell_size;
    long long cols, rows;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "ddLLd", kwlist, &x, &y, &cols, &rows, &cell_size)) {
        return nullptr;
    }
    long long col = static_cast<long long>(std::floor(x / cell_size));
    long long row = static_cast<long long>(std::floor(y / cell_size));
    if (col < 0) col = 0;
    if (col > cols - 1) col = cols - 1;
    if (row < 0) row = 0;
    if (row > rows - 1) row = rows - 1;
    return Py_BuildValue("(LL)", col, row);
}

static PyObject* py_cell_center(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("col"),
        const_cast<char*>("row"),
        const_cast<char*>("cell_size"),
        nullptr
    };
    long long col, row;
    double cell_size;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "LLd", kwlist, &col, &row, &cell_size)) {
        return nullptr;
    }
    return Py_BuildValue("(dd)", (static_cast<double>(col) + 0.5) * cell_size,
                         (static_cast<double>(row) + 0.5) * cell_size);
}

static PyObject* py_is_within_pickup_radius(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("tank_x"),
        const_cast<char*>("tank_y"),
        const_cast<char*>("pickup_x"),
        const_cast<char*>("pickup_y"),
        const_cast<char*>("pickup_radius"),
        nullptr
    };
    double tx, ty, px, py, pr = 24.0;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "dddd|d", kwlist, &tx, &ty, &px, &py, &pr)) {
        return nullptr;
    }
    return PyBool_FromLong(std::hypot(tx - px, ty - py) <= pr ? 1 : 0);
}

static PyObject* py_can_bullet_hit_target(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("target_id"),
        const_cast<char*>("owner_id"),
        const_cast<char*>("bounces_made"),
        const_cast<char*>("age"),
        const_cast<char*>("self_damage_enabled"),
        const_cast<char*>("self_damage_grace"),
        nullptr
    };
    PyObject* target_id = nullptr;
    PyObject* owner_id = nullptr;
    int bounces_made = 0;
    double age = 0.0;
    int self_damage_enabled = 1;
    double self_damage_grace = 0.15;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "OOid|pd", kwlist,
            &target_id, &owner_id, &bounces_made, &age,
            &self_damage_enabled, &self_damage_grace)) {
        return nullptr;
    }
    int eq = PyObject_RichCompareBool(target_id, owner_id, Py_EQ);
    if (eq < 0) return nullptr;
    if (!eq) Py_RETURN_TRUE;
    if (!self_damage_enabled) Py_RETURN_FALSE;
    return PyBool_FromLong((bounces_made > 0 || age >= self_damage_grace) ? 1 : 0);
}

static PyObject* py_can_laser_hit_target(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("target_id"),
        const_cast<char*>("shooter_id"),
        const_cast<char*>("segment_index"),
        const_cast<char*>("self_damage_enabled"),
        nullptr
    };
    PyObject* target_id = nullptr;
    PyObject* shooter_id = nullptr;
    int segment_index = 0;
    int self_damage_enabled = 1;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "OOi|p", kwlist,
            &target_id, &shooter_id, &segment_index, &self_damage_enabled)) {
        return nullptr;
    }
    int eq = PyObject_RichCompareBool(target_id, shooter_id, Py_EQ);
    if (eq < 0) return nullptr;
    if (!eq) Py_RETURN_TRUE;
    return PyBool_FromLong((segment_index > 0 && self_damage_enabled) ? 1 : 0);
}

static PyObject* py_closest_point_on_segment(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("px"),
        const_cast<char*>("py"),
        const_cast<char*>("x1"),
        const_cast<char*>("y1"),
        const_cast<char*>("x2"),
        const_cast<char*>("y2"),
        nullptr
    };
    double px, py, x1, y1, x2, y2;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "dddddd", kwlist, &px, &py, &x1, &y1, &x2, &y2)) {
        return nullptr;
    }
    const double abx = x2 - x1;
    const double aby = y2 - y1;
    const double ab_len_sq = abx * abx + aby * aby;
    if (ab_len_sq <= EPS) {
        return Py_BuildValue("(dd)", x1, y1);
    }
    const double s = clamp01(((px - x1) * abx + (py - y1) * aby) / ab_len_sq);
    return Py_BuildValue("(dd)", x1 + s * abx, y1 + s * aby);
}

static PyObject* py_segment_intersection(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("ax"),
        const_cast<char*>("ay"),
        const_cast<char*>("dx"),
        const_cast<char*>("dy"),
        const_cast<char*>("x1"),
        const_cast<char*>("y1"),
        const_cast<char*>("x2"),
        const_cast<char*>("y2"),
        const_cast<char*>("t_min"),
        nullptr
    };
    double ax, ay, dx, dy, x1, y1, x2, y2, t_min = 0.0;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "dddddddd|d", kwlist,
            &ax, &ay, &dx, &dy, &x1, &y1, &x2, &y2, &t_min)) {
        return nullptr;
    }
    const double wx = x2 - x1;
    const double wy = y2 - y1;
    const double denom = dx * wy - dy * wx;
    if (std::fabs(denom) <= EPS) Py_RETURN_NONE;
    const double qpx = x1 - ax;
    const double qpy = y1 - ay;
    const double t = (qpx * wy - qpy * wx) / denom;
    const double u = (qpx * dy - qpy * dx) / denom;
    if ((t_min - EPS) <= t && t <= (1.0 + EPS) && (-U_EPS) <= u && u <= (1.0 + U_EPS)) {
        return Py_BuildValue("(dd)", clamp01(t), clamp01(u));
    }
    Py_RETURN_NONE;
}

static PyObject* py_segment_circle_intersection(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("ax"),
        const_cast<char*>("ay"),
        const_cast<char*>("dx"),
        const_cast<char*>("dy"),
        const_cast<char*>("cx"),
        const_cast<char*>("cy"),
        const_cast<char*>("radius"),
        nullptr
    };
    double ax, ay, dx, dy, cx, cy, radius;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "ddddddd", kwlist,
            &ax, &ay, &dx, &dy, &cx, &cy, &radius)) {
        return nullptr;
    }
    double t = 0.0;
    if (segment_circle_intersection_impl(ax, ay, dx, dy, cx, cy, radius, t)) {
        return PyFloat_FromDouble(t);
    }
    Py_RETURN_NONE;
}

static PyObject* py_segment_hits_any_wall(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x1"),
        const_cast<char*>("y1"),
        const_cast<char*>("x2"),
        const_cast<char*>("y2"),
        const_cast<char*>("walls"),
        const_cast<char*>("eps"),
        nullptr
    };
    double x1, y1, x2, y2, eps = 1e-4;
    PyObject* walls_obj = nullptr;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "ddddO|d", kwlist,
            &x1, &y1, &x2, &y2, &walls_obj, &eps)) {
        return nullptr;
    }
    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    const auto& walls = *(walls_ref.ptr);

    const double dx = x2 - x1;
    const double dy = y2 - y1;
    const double min_x = std::min(x1, x2) - eps;
    const double max_x = std::max(x1, x2) + eps;
    const double min_y = std::min(y1, y2) - eps;
    const double max_y = std::max(y1, y2) + eps;
    const double t_lo = eps;
    const double t_hi = 1.0 - eps;

    for (const auto& w : walls) {
        if (w.max_x < min_x || w.min_x > max_x || w.max_y < min_y || w.min_y > max_y) {
            continue;
        }
        double t_hit, u_hit;
        if (segment_intersection_impl(x1, y1, dx, dy, w, 0.0, t_hit, u_hit)) {
            if (t_hit > t_lo && t_hit < t_hi) {
                Py_RETURN_TRUE;
            }
        }
    }
    Py_RETURN_FALSE;
}

static PyObject* py_advance_tank_speed(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("current_speed"),
        const_cast<char*>("move"),
        const_cast<char*>("forward_speed"),
        const_cast<char*>("backward_speed"),
        const_cast<char*>("acceleration"),
        const_cast<char*>("deceleration"),
        const_cast<char*>("dt"),
        nullptr
    };
    double current_speed = 0.0;
    int move = 0;
    double forward_speed = 150.0;
    double backward_speed = 100.0;
    double acceleration = 900.0;
    double deceleration = 1100.0;
    double dt = 1.0 / 60.0;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "di|ddddd", kwlist,
            &current_speed, &move, &forward_speed, &backward_speed,
            &acceleration, &deceleration, &dt)) {
        return nullptr;
    }
    return PyFloat_FromDouble(advance_tank_speed_impl(
        current_speed, move, forward_speed, backward_speed, acceleration, deceleration, dt
    ));
}

static PyObject* py_resolve_circle_walls(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x"),
        const_cast<char*>("y"),
        const_cast<char*>("prev_x"),
        const_cast<char*>("prev_y"),
        const_cast<char*>("radius"),
        const_cast<char*>("walls"),
        const_cast<char*>("arena_width"),
        const_cast<char*>("arena_height"),
        const_cast<char*>("passes"),
        const_cast<char*>("obstacles"),
        nullptr
    };
    double x, y, prev_x, prev_y, radius, arena_width, arena_height;
    PyObject* walls_obj = nullptr;
    int passes = 3;
    PyObject* obstacles_obj = nullptr;
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "dddddOdd|iO", kwlist,
            &x, &y, &prev_x, &prev_y, &radius, &walls_obj,
            &arena_width, &arena_height, &passes, &obstacles_obj)) {
        return nullptr;
    }
    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder obstacles;
    if (!obstacles.bind(obstacles_obj)) return nullptr;

    double out_x, out_y;
    resolve_circle_walls_impl(
        x, y, prev_x, prev_y, radius, *(walls_ref.ptr),
        arena_width, arena_height, passes, obstacles.items,
        out_x, out_y
    );
    return Py_BuildValue("(dd)", out_x, out_y);
}

static PyObject* py_step_tank_kinematics_inertial(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x"),
        const_cast<char*>("y"),
        const_cast<char*>("angle"),
        const_cast<char*>("current_speed"),
        const_cast<char*>("move"),
        const_cast<char*>("turn"),
        const_cast<char*>("walls"),
        const_cast<char*>("arena_width"),
        const_cast<char*>("arena_height"),
        const_cast<char*>("dt"),
        const_cast<char*>("tank_radius"),
        const_cast<char*>("forward_speed"),
        const_cast<char*>("backward_speed"),
        const_cast<char*>("acceleration"),
        const_cast<char*>("deceleration"),
        const_cast<char*>("turn_speed"),
        const_cast<char*>("relaxation_passes"),
        const_cast<char*>("obstacles"),
        nullptr
    };
    double x, y, angle, current_speed, arena_width, arena_height, dt;
    int move, turn;
    PyObject* walls_obj = nullptr;
    double tank_radius = 14.0;
    double forward_speed = 150.0;
    double backward_speed = 100.0;
    double acceleration = 900.0;
    double deceleration = 1100.0;
    double turn_speed = 3.4;
    int relaxation_passes = 3;
    PyObject* obstacles_obj = nullptr;

    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "ddddiiOddd|ddddddiO", kwlist,
            &x, &y, &angle, &current_speed, &move, &turn, &walls_obj,
            &arena_width, &arena_height, &dt,
            &tank_radius, &forward_speed, &backward_speed,
            &acceleration, &deceleration, &turn_speed,
            &relaxation_passes, &obstacles_obj)) {
        return nullptr;
    }

    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder obstacles;
    if (!obstacles.bind(obstacles_obj)) return nullptr;

    const int move_i = std::max(-1, std::min(1, move));
    const int turn_i = std::max(-1, std::min(1, turn));
    const double new_angle = wrap_angle(angle + turn_i * turn_speed * dt);
    const double new_speed = advance_tank_speed_impl(
        current_speed, move_i, forward_speed, backward_speed, acceleration, deceleration, dt
    );
    const double ux = std::cos(new_angle);
    const double uy = std::sin(new_angle);
    const double cand_x = x + ux * new_speed * dt;
    const double cand_y = y + uy * new_speed * dt;

    double fx, fy;
    resolve_circle_walls_impl(
        cand_x, cand_y, x, y, tank_radius, *(walls_ref.ptr),
        arena_width, arena_height, relaxation_passes, obstacles.items,
        fx, fy
    );

    double actual_speed = new_speed;
    if (dt > EPS) {
        const double achieved = ((fx - x) * ux + (fy - y) * uy) / dt;
        if (new_speed >= 0.0) {
            actual_speed = std::max(0.0, std::min(new_speed, achieved));
        } else {
            actual_speed = std::min(0.0, std::max(new_speed, achieved));
        }
    }
    return Py_BuildValue("(dddd)", fx, fy, new_angle, actual_speed);
}

static PyObject* py_step_tank_kinematics(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x"),
        const_cast<char*>("y"),
        const_cast<char*>("angle"),
        const_cast<char*>("move"),
        const_cast<char*>("turn"),
        const_cast<char*>("walls"),
        const_cast<char*>("arena_width"),
        const_cast<char*>("arena_height"),
        const_cast<char*>("dt"),
        const_cast<char*>("tank_radius"),
        const_cast<char*>("forward_speed"),
        const_cast<char*>("backward_speed"),
        const_cast<char*>("turn_speed"),
        const_cast<char*>("relaxation_passes"),
        const_cast<char*>("obstacles"),
        nullptr
    };
    double x, y, angle, arena_width, arena_height, dt;
    int move, turn;
    PyObject* walls_obj = nullptr;
    double tank_radius = 14.0;
    double forward_speed = 150.0;
    double backward_speed = 100.0;
    double turn_speed = 3.4;
    int relaxation_passes = 3;
    PyObject* obstacles_obj = nullptr;

    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "dddiiOddd|ddddiO", kwlist,
            &x, &y, &angle, &move, &turn, &walls_obj,
            &arena_width, &arena_height, &dt,
            &tank_radius, &forward_speed, &backward_speed,
            &turn_speed, &relaxation_passes, &obstacles_obj)) {
        return nullptr;
    }

    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder obstacles;
    if (!obstacles.bind(obstacles_obj)) return nullptr;

    const int move_i = std::max(-1, std::min(1, move));
    const int turn_i = std::max(-1, std::min(1, turn));
    const double new_angle = wrap_angle(angle + turn_i * turn_speed * dt);
    const double speed = (move_i > 0) ? forward_speed : ((move_i < 0) ? -backward_speed : 0.0);
    const double cand_x = x + std::cos(new_angle) * speed * dt;
    const double cand_y = y + std::sin(new_angle) * speed * dt;

    double fx, fy;
    resolve_circle_walls_impl(
        cand_x, cand_y, x, y, tank_radius, *(walls_ref.ptr),
        arena_width, arena_height, relaxation_passes, obstacles.items,
        fx, fy
    );
    return Py_BuildValue("(ddd)", fx, fy, new_angle);
}

static PyObject* build_points_tuple(const std::vector<std::pair<double, double>>& pts) {
    PyObject* tup = PyTuple_New(static_cast<Py_ssize_t>(pts.size()));
    if (!tup) return nullptr;
    for (std::size_t i = 0; i < pts.size(); ++i) {
        PyObject* pt = Py_BuildValue("(dd)", pts[i].first, pts[i].second);
        if (!pt) {
            Py_DECREF(tup);
            return nullptr;
        }
        PyTuple_SET_ITEM(tup, static_cast<Py_ssize_t>(i), pt);
    }
    return tup;
}

static PyObject* make_bullet_result(
    double x, double y, double vx, double vy,
    int bounces_left, int bounces_this_step,
    const std::string* hit_id, bool has_hit_pos, double hit_x, double hit_y,
    bool destroyed_by_bounce_limit,
    const std::vector<std::pair<double, double>>& path_points
) {
    if (!k_BulletStepResult) {
        PyErr_SetString(PyExc_RuntimeError, "Result types not registered");
        return nullptr;
    }
    PyObject* py_pts = build_points_tuple(path_points);
    if (!py_pts) return nullptr;

    PyObject* py_hit_id = hit_id
        ? PyUnicode_FromStringAndSize(hit_id->data(), static_cast<Py_ssize_t>(hit_id->size()))
        : (Py_INCREF(Py_None), Py_None);
    if (!py_hit_id) {
        Py_DECREF(py_pts);
        return nullptr;
    }

    PyObject* py_hit_pos = has_hit_pos
        ? Py_BuildValue("(dd)", hit_x, hit_y)
        : (Py_INCREF(Py_None), Py_None);
    if (!py_hit_pos) {
        Py_DECREF(py_pts);
        Py_DECREF(py_hit_id);
        return nullptr;
    }

    PyObject* py_destroyed = PyBool_FromLong(destroyed_by_bounce_limit ? 1 : 0);
    PyObject* res = PyObject_CallFunction(
        k_BulletStepResult, "ddddiiOOOO",
        x, y, vx, vy, bounces_left, bounces_this_step,
        py_hit_id, py_hit_pos, py_destroyed, py_pts
    );
    Py_DECREF(py_pts);
    Py_DECREF(py_hit_id);
    Py_DECREF(py_hit_pos);
    Py_DECREF(py_destroyed);
    return res;
}

static PyObject* py_step_bullet_ccd(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("x"),
        const_cast<char*>("y"),
        const_cast<char*>("vx"),
        const_cast<char*>("vy"),
        const_cast<char*>("bounces_left"),
        const_cast<char*>("walls"),
        const_cast<char*>("dt"),
        const_cast<char*>("targets"),
        const_cast<char*>("bullet_radius"),
        const_cast<char*>("max_substeps"),
        const_cast<char*>("target_filter"),
        nullptr
    };
    double x, y, vx, vy, dt;
    int bounces_left;
    PyObject* walls_obj = nullptr;
    PyObject* targets_obj = nullptr;
    double bullet_radius = 4.0;
    int max_substeps = 8;
    PyObject* target_filter = nullptr;

    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "ddddiOd|OdiO", kwlist,
            &x, &y, &vx, &vy, &bounces_left, &walls_obj, &dt,
            &targets_obj, &bullet_radius, &max_substeps, &target_filter)) {
        return nullptr;
    }

    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder targets;
    if (!targets.bind(targets_obj)) return nullptr;
    const auto& walls = *(walls_ref.ptr);

    double cx = x;
    double cy = y;
    double cvx = vx;
    double cvy = vy;
    int rem_bounces = bounces_left;
    int bounces_this_step = 0;
    double rem_dt = std::max(0.0, dt);
    std::vector<std::pair<double, double>> path_points;
    path_points.reserve(static_cast<std::size_t>(std::max(2, max_substeps + 1)));
    path_points.emplace_back(cx, cy);
    std::vector<int> last_hit_walls;

    const int n_sub = std::max(1, max_substeps);
    for (int step = 0; step < n_sub; ++step) {
        if (rem_dt <= EPS) break;
        const double dx = cvx * rem_dt;
        const double dy = cvy * rem_dt;

        WallHitResult wall_hit = find_earliest_wall_hits_impl(
            cx, cy, dx, dy, cvx, cvy, walls, last_hit_walls
        );
        TargetHitResult target_hit = find_earliest_target_hit_impl(
            cx, cy, dx, dy, targets.items, walls,
            bullet_radius, bounces_this_step, dt - rem_dt,
            target_filter, rem_dt
        );
        if (target_hit.error) return nullptr;

        const double wall_limit = wall_hit.hit ? wall_hit.min_t : 1.0;
        if (target_hit.hit && target_hit.t <= wall_limit) {
            path_points.emplace_back(target_hit.hx, target_hit.hy);
            return make_bullet_result(
                target_hit.hx, target_hit.hy, cvx, cvy,
                rem_bounces, bounces_this_step,
                &target_hit.target_id, true, target_hit.hx, target_hit.hy,
                false, path_points
            );
        }

        if (wall_hit.hit) {
            path_points.emplace_back(wall_hit.hx, wall_hit.hy);
            if (rem_bounces <= 0) {
                return make_bullet_result(
                    wall_hit.hx, wall_hit.hy, cvx, cvy,
                    0, bounces_this_step,
                    nullptr, true, wall_hit.hx, wall_hit.hy,
                    true, path_points
                );
            }
            rem_bounces -= 1;
            bounces_this_step += 1;
            cvx = wall_hit.nvx;
            cvy = wall_hit.nvy;
            cx = wall_hit.hx + wall_hit.pnx * RAY_NUDGE;
            cy = wall_hit.hy + wall_hit.pny * RAY_NUDGE;
            last_hit_walls = std::move(wall_hit.tied_indices);
            rem_dt *= std::max(0.0, 1.0 - wall_hit.min_t);
        } else {
            cx += dx;
            cy += dy;
            path_points.emplace_back(cx, cy);
            rem_dt = 0.0;
            break;
        }
    }

    return make_bullet_result(
        cx, cy, cvx, cvy,
        rem_bounces, bounces_this_step,
        nullptr, false, 0.0, 0.0,
        false, path_points
    );
}

static PyObject* make_muzzle_result(
    double x, double y, double vx, double vy,
    int bounces_left, int bounce_count,
    const std::string* hit_id, bool has_hit_pos, double hit_x, double hit_y,
    bool destroyed
) {
    if (!k_MuzzleSpawnResult) {
        PyErr_SetString(PyExc_RuntimeError, "Result types not registered");
        return nullptr;
    }
    PyObject* py_hit_id = hit_id
        ? PyUnicode_FromStringAndSize(hit_id->data(), static_cast<Py_ssize_t>(hit_id->size()))
        : (Py_INCREF(Py_None), Py_None);
    if (!py_hit_id) return nullptr;

    PyObject* py_hit_pos = has_hit_pos
        ? Py_BuildValue("(dd)", hit_x, hit_y)
        : (Py_INCREF(Py_None), Py_None);
    if (!py_hit_pos) {
        Py_DECREF(py_hit_id);
        return nullptr;
    }

    PyObject* py_destroyed = PyBool_FromLong(destroyed ? 1 : 0);
    PyObject* res = PyObject_CallFunction(
        k_MuzzleSpawnResult, "ddddiiOOO",
        x, y, vx, vy, bounces_left, bounce_count,
        py_hit_id, py_hit_pos, py_destroyed
    );
    Py_DECREF(py_hit_id);
    Py_DECREF(py_hit_pos);
    Py_DECREF(py_destroyed);
    return res;
}

static PyObject* py_trace_muzzle_spawn(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("tank_x"),
        const_cast<char*>("tank_y"),
        const_cast<char*>("angle"),
        const_cast<char*>("barrel_length"),
        const_cast<char*>("bullet_speed"),
        const_cast<char*>("max_bounces"),
        const_cast<char*>("walls"),
        const_cast<char*>("targets"),
        const_cast<char*>("bullet_radius"),
        const_cast<char*>("max_substeps"),
        nullptr
    };
    double tank_x, tank_y, angle, barrel_length, bullet_speed;
    int max_bounces;
    PyObject* walls_obj = nullptr;
    PyObject* targets_obj = nullptr;
    double bullet_radius = 4.0;
    int max_substeps = 8;

    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "dddddiO|Odi", kwlist,
            &tank_x, &tank_y, &angle, &barrel_length, &bullet_speed,
            &max_bounces, &walls_obj, &targets_obj, &bullet_radius, &max_substeps)) {
        return nullptr;
    }

    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder targets;
    if (!targets.bind(targets_obj)) return nullptr;
    const auto& walls = *(walls_ref.ptr);

    double cx = tank_x;
    double cy = tank_y;
    double ux = std::cos(angle);
    double uy = std::sin(angle);
    double rem_dist = std::max(0.0, barrel_length);
    int bounce_count = 0;
    int rem_bounces = max_bounces;
    std::vector<int> last_hit_walls;

    const int n_sub = std::max(1, max_substeps);
    for (int step = 0; step < n_sub; ++step) {
        if (rem_dist <= EPS) break;
        const double dx = ux * rem_dist;
        const double dy = uy * rem_dist;

        WallHitResult wall_hit = find_earliest_wall_hits_impl(
            cx, cy, dx, dy, ux, uy, walls, last_hit_walls
        );
        TargetHitResult target_hit = find_earliest_target_hit_impl(
            cx, cy, dx, dy, targets.items, walls,
            bullet_radius, bounce_count, 0.0, nullptr, 0.0
        );
        if (target_hit.error) return nullptr;

        const double wall_limit = wall_hit.hit ? wall_hit.min_t : 1.0;
        if (target_hit.hit && target_hit.t <= wall_limit) {
            return make_muzzle_result(
                target_hit.hx, target_hit.hy, ux * bullet_speed, uy * bullet_speed,
                rem_bounces, bounce_count,
                &target_hit.target_id, true, target_hit.hx, target_hit.hy,
                false
            );
        }

        if (wall_hit.hit) {
            if (rem_bounces <= 0) {
                return make_muzzle_result(
                    wall_hit.hx, wall_hit.hy, ux * bullet_speed, uy * bullet_speed,
                    0, bounce_count,
                    nullptr, true, wall_hit.hx, wall_hit.hy,
                    true
                );
            }
            rem_bounces -= 1;
            bounce_count += 1;
            const double u_len = std::hypot(wall_hit.nvx, wall_hit.nvy);
            if (u_len > EPS) {
                ux = wall_hit.nvx / u_len;
                uy = wall_hit.nvy / u_len;
            }
            cx = wall_hit.hx + wall_hit.pnx * RAY_NUDGE;
            cy = wall_hit.hy + wall_hit.pny * RAY_NUDGE;
            last_hit_walls = std::move(wall_hit.tied_indices);
            rem_dist *= std::max(0.0, 1.0 - wall_hit.min_t);
        } else {
            cx += dx;
            cy += dy;
            rem_dist = 0.0;
            break;
        }
    }

    return make_muzzle_result(
        cx, cy, ux * bullet_speed, uy * bullet_speed,
        rem_bounces, bounce_count,
        nullptr, false, 0.0, 0.0,
        false
    );
}

static PyObject* py_trace_laser_beam(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    static char* kwlist[] = {
        const_cast<char*>("origin_x"),
        const_cast<char*>("origin_y"),
        const_cast<char*>("angle"),
        const_cast<char*>("walls"),
        const_cast<char*>("targets"),
        const_cast<char*>("max_length"),
        const_cast<char*>("max_bounces"),
        const_cast<char*>("max_substeps_extra"),
        nullptr
    };
    double origin_x, origin_y, angle;
    PyObject* walls_obj = nullptr;
    PyObject* targets_obj = nullptr;
    double max_length = 1200.0;
    int max_bounces = 5;
    int max_substeps_extra = 0;

    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "dddO|Odii", kwlist,
            &origin_x, &origin_y, &angle, &walls_obj,
            &targets_obj, &max_length, &max_bounces, &max_substeps_extra)) {
        return nullptr;
    }

    if (!k_LaserTargetHit || !k_LaserTraceResult) {
        PyErr_SetString(PyExc_RuntimeError, "Result types not registered");
        return nullptr;
    }

    WallViewRef walls_ref;
    if (!walls_ref.bind(walls_obj)) return nullptr;
    TargetListHolder targets;
    if (!targets.bind(targets_obj)) return nullptr;
    const auto& walls = *(walls_ref.ptr);

    double ox = origin_x;
    double oy = origin_y;
    double ux = std::cos(angle);
    double uy = std::sin(angle);
    double rem_len = std::max(0.0, max_length);
    double traveled = 0.0;
    int bounces_used = 0;

    const int total_segments = std::max(1, max_bounces + 1 + std::max(0, max_substeps_extra));
    std::vector<std::pair<double, double>> points;
    points.reserve(static_cast<std::size_t>(total_segments + 1));
    points.emplace_back(ox, oy);

    struct LaserHitCpp {
        std::string target_id;
        int segment_index;
        double x;
        double y;
        double dist;
    };
    std::vector<LaserHitCpp> all_hits;
    std::vector<LaserHitCpp> seg_hits;
    std::vector<int> last_hit_walls;

    for (int seg_idx = 0; seg_idx < total_segments; ++seg_idx) {
        if (rem_len <= EPS) break;
        const double dx = ux * rem_len;
        const double dy = uy * rem_len;

        WallHitResult wall_hit = find_earliest_wall_hits_impl(
            ox, oy, dx, dy, ux, uy, walls, last_hit_walls
        );
        const double seg_t_end = wall_hit.hit ? wall_hit.min_t : 1.0;
        const double seg_len = seg_t_end * rem_len;
        const double end_x = wall_hit.hit ? wall_hit.hx : (ox + dx);
        const double end_y = wall_hit.hit ? wall_hit.hy : (oy + dy);

        seg_hits.clear();
        const double max_target_t = wall_hit.hit ? (seg_t_end - EPS) : (1.0 + EPS);
        for (const auto& target : targets.items) {
            double t_hit = 0.0;
            if (!segment_circle_intersection_impl(ox, oy, dx, dy, target.x, target.y, target.radius, t_hit)) {
                continue;
            }
            if (t_hit <= max_target_t) {
                const double hx = ox + t_hit * dx;
                const double hy = oy + t_hit * dy;
                if (segment_blocked_by_wall_impl(hx, hy, target.x, target.y, walls)) {
                    continue;
                }
                seg_hits.push_back(LaserHitCpp{
                    target.id, seg_idx, hx, hy, traveled + t_hit * rem_len
                });
            }
        }
        std::sort(seg_hits.begin(), seg_hits.end(), [](const LaserHitCpp& a, const LaserHitCpp& b) {
            if (a.dist != b.dist) return a.dist < b.dist;
            return a.target_id < b.target_id;
        });
        for (auto& h : seg_hits) {
            all_hits.push_back(std::move(h));
        }

        points.emplace_back(end_x, end_y);
        traveled += seg_len;
        rem_len = std::max(0.0, rem_len - seg_len);

        if (!wall_hit.hit || bounces_used >= max_bounces || rem_len <= EPS) {
            break;
        }

        const double u_len = std::hypot(wall_hit.nvx, wall_hit.nvy);
        if (u_len > EPS) {
            ux = wall_hit.nvx / u_len;
            uy = wall_hit.nvy / u_len;
        }
        ox = end_x + wall_hit.pnx * RAY_NUDGE;
        oy = end_y + wall_hit.pny * RAY_NUDGE;
        last_hit_walls = std::move(wall_hit.tied_indices);
        bounces_used += 1;
    }

    PyObject* py_pts = build_points_tuple(points);
    if (!py_pts) return nullptr;

    PyObject* py_hits = PyTuple_New(static_cast<Py_ssize_t>(all_hits.size()));
    if (!py_hits) {
        Py_DECREF(py_pts);
        return nullptr;
    }
    for (std::size_t i = 0; i < all_hits.size(); ++i) {
        const auto& h = all_hits[i];
        PyObject* py_tid = PyUnicode_FromStringAndSize(
            h.target_id.data(), static_cast<Py_ssize_t>(h.target_id.size())
        );
        if (!py_tid) {
            Py_DECREF(py_pts);
            Py_DECREF(py_hits);
            return nullptr;
        }
        PyObject* item = PyObject_CallFunction(
            k_LaserTargetHit, "Oiddd", py_tid, h.segment_index, h.x, h.y, h.dist
        );
        Py_DECREF(py_tid);
        if (!item) {
            Py_DECREF(py_pts);
            Py_DECREF(py_hits);
            return nullptr;
        }
        PyTuple_SET_ITEM(py_hits, static_cast<Py_ssize_t>(i), item);
    }

    PyObject* res = PyObject_CallFunction(
        k_LaserTraceResult, "OOdi", py_pts, py_hits, traveled, bounces_used
    );
    Py_DECREF(py_pts);
    Py_DECREF(py_hits);
    return res;
}

static PyMethodDef PhysicsMethods[] = {
    {"_register_result_types", py_register_result_types, METH_VARARGS,
     "Internal: register dataclass constructors for native return values."},
    {"compile_walls", py_compile_walls, METH_O,
     "Pre-compile a sequence of WallLike objects into a fast C++ CompiledWalls buffer."},
    {"world_to_cell", reinterpret_cast<PyCFunction>(py_world_to_cell),
     METH_VARARGS | METH_KEYWORDS, "Exact world-to-grid cell mapping."},
    {"cell_center", reinterpret_cast<PyCFunction>(py_cell_center),
     METH_VARARGS | METH_KEYWORDS, "Exact center world coordinates of grid cell (col, row)."},
    {"is_within_pickup_radius", reinterpret_cast<PyCFunction>(py_is_within_pickup_radius),
     METH_VARARGS | METH_KEYWORDS, "Exact power-up pickup collision test."},
    {"can_bullet_hit_target", reinterpret_cast<PyCFunction>(py_can_bullet_hit_target),
     METH_VARARGS | METH_KEYWORDS, "Exact bullet hit eligibility rule."},
    {"can_laser_hit_target", reinterpret_cast<PyCFunction>(py_can_laser_hit_target),
     METH_VARARGS | METH_KEYWORDS, "Exact laser hit eligibility rule."},
    {"closest_point_on_segment", reinterpret_cast<PyCFunction>(py_closest_point_on_segment),
     METH_VARARGS | METH_KEYWORDS, "Closest point on a 2D line segment."},
    {"segment_intersection", reinterpret_cast<PyCFunction>(py_segment_intersection),
     METH_VARARGS | METH_KEYWORDS, "Parametric 2D segment intersection."},
    {"segment_circle_intersection", reinterpret_cast<PyCFunction>(py_segment_circle_intersection),
     METH_VARARGS | METH_KEYWORDS, "Earliest parametric segment-circle intersection."},
    {"segment_hits_any_wall", reinterpret_cast<PyCFunction>(py_segment_hits_any_wall),
     METH_VARARGS | METH_KEYWORDS, "Return True if open segment (x1,y1)->(x2,y2) intersects any wall."},
    {"advance_tank_speed", reinterpret_cast<PyCFunction>(py_advance_tank_speed),
     METH_VARARGS | METH_KEYWORDS, "Advance signed tank linear speed with inertia."},
    {"resolve_circle_walls", reinterpret_cast<PyCFunction>(py_resolve_circle_walls),
     METH_VARARGS | METH_KEYWORDS, "Resolve circle collisions against obstacles, walls, and bounds."},
    {"step_tank_kinematics_inertial", reinterpret_cast<PyCFunction>(py_step_tank_kinematics_inertial),
     METH_VARARGS | METH_KEYWORDS, "Advance tank pose and linear speed by one step with inertia."},
    {"step_tank_kinematics", reinterpret_cast<PyCFunction>(py_step_tank_kinematics),
     METH_VARARGS | METH_KEYWORDS, "Advance tank pose by one step with wall sliding."},
    {"step_bullet_ccd", reinterpret_cast<PyCFunction>(py_step_bullet_ccd),
     METH_VARARGS | METH_KEYWORDS, "Continuous collision detection step for bouncing bullets."},
    {"trace_muzzle_spawn", reinterpret_cast<PyCFunction>(py_trace_muzzle_spawn),
     METH_VARARGS | METH_KEYWORDS, "Trace bullet spawn along barrel with wall bounce and instant hit."},
    {"trace_laser_beam", reinterpret_cast<PyCFunction>(py_trace_laser_beam),
     METH_VARARGS | METH_KEYWORDS, "Trace multi-bounce penetrating laser beam."},
    {nullptr, nullptr, 0, nullptr}
};

static struct PyModuleDef physics_module = {
    PyModuleDef_HEAD_INIT,
    "_physics_cpp",
    "Native C++17 deterministic physics & collision kernel for Tank Arena.",
    -1,
    PhysicsMethods
};

}  // namespace

PyMODINIT_FUNC PyInit__physics_cpp(void) {
    if (PyType_Ready(&CompiledWallsType) < 0) return nullptr;

    k_x1 = PyUnicode_InternFromString("x1");
    k_y1 = PyUnicode_InternFromString("y1");
    k_x2 = PyUnicode_InternFromString("x2");
    k_y2 = PyUnicode_InternFromString("y2");
    k_target_id = PyUnicode_InternFromString("target_id");
    k_x = PyUnicode_InternFromString("x");
    k_y = PyUnicode_InternFromString("y");
    k_radius = PyUnicode_InternFromString("radius");
    if (!k_x1 || !k_y1 || !k_x2 || !k_y2 || !k_target_id || !k_x || !k_y || !k_radius) {
        return nullptr;
    }

    PyObject* m = PyModule_Create(&physics_module);
    if (!m) return nullptr;

    Py_INCREF(&CompiledWallsType);
    if (PyModule_AddObject(m, "CompiledWalls", reinterpret_cast<PyObject*>(&CompiledWallsType)) < 0) {
        Py_DECREF(&CompiledWallsType);
        Py_DECREF(m);
        return nullptr;
    }

    return m;
}
