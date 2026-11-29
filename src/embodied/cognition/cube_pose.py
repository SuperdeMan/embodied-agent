"""Estimate a known cube from masked RGB-D surface measurements.

从掩码内的 RGB-D 表面测量估计已知边长的方块位姿。
"""

from __future__ import annotations

import math
from itertools import permutations

import numpy as np

from embodied.control.camera import CameraModel
from embodied.control.hal import Pose


def exclude_support_plane(mask: np.ndarray, depth: np.ndarray, cam: CameraModel, side: float) -> np.ndarray:
    """Remove mask pixels coplanar with a broad measured horizontal surface.

    由掩码外的稀疏深度测量宽阔水平支撑面，排除落在该面上的掩码像素。
    """
    if not math.isfinite(side) or side <= 0 or mask.shape != depth.shape:
        return mask
    rows, cols = np.mgrid[8:depth.shape[0]:16, 8:depth.shape[1]:16]
    samples = depth[rows, cols]
    valid = ~mask[rows, cols] & np.isfinite(samples) & (samples > 0)
    minimum = max(12, math.ceil(samples.size * 0.12))
    if np.count_nonzero(valid) < minimum:
        return mask
    points = cam.backproject_points(cols[valid], rows[valid], samples[valid])
    tolerance = side * 0.02
    height_bins, counts = np.unique(np.rint(points[:, 2] / tolerance), return_counts=True)
    peak = height_bins[np.argmax(counts)] * tolerance
    surface = points[np.abs(points[:, 2] - peak) <= tolerance]
    if len(surface) < minimum or np.min(np.ptp(surface[:, :2], axis=0)) < 4 * side:
        return mask
    # 只剔除实测共面点。悬空、倾斜物体的坐标及姿态仍由其可见像素给出。
    # Reject only measured coplanar pixels. Airborne and tilted targets retain their measured geometry.
    y, x = np.nonzero(mask)
    points = cam.backproject_points(x, y, depth[y, x])
    height = np.median(surface[:, 2])
    deviation = np.median(np.abs(surface[:, 2] - height))
    # 用支撑面的实测深度散布区分桌面和贴近桌面的侧面边缘。
    # Size the rejection band from measured depth scatter so a near-table sidewall edge survives.
    band = np.clip(4.5 * deviation, 0.001 * side, tolerance)
    keep = np.abs(points[:, 2] - height) > band
    clean = mask.copy()
    clean[y, x] = keep
    return clean


def _visible_planes(points, normals, expected_pixels, side):
    """Group camera-facing normals and robustly locate up to three orthogonal faces.

    将朝向相机的法向聚类，稳健定位至多三个互相垂直的表面。
    """
    axes, offsets, centers = [], [], []
    minimum = max(7, expected_pixels * 0.015)
    for _ in range(5):
        if len(normals) < minimum:
            break
        bins, counts = np.unique(np.rint(normals * 12).astype(np.int16), axis=0, return_counts=True)
        direction = bins[np.argmax(counts)].astype(float)
        direction /= np.linalg.norm(direction)
        members = normals @ direction > 0.978
        if not members.any():
            break
        group, patch = normals[members], points[members]
        normals, points = normals[~members], points[~members]
        if len(group) < minimum:
            continue
        direction = np.median(group, axis=0)
        direction /= np.linalg.norm(direction)
        if any(abs(previous @ direction) > 0.20 for previous in axes):
            continue
        distances = patch @ direction
        plane = np.median(distances)
        patch = patch[np.abs(distances - plane) < side * 0.035]
        if len(patch) >= minimum:
            axes.append(direction)
            offsets.append(plane - side / 2)
            centers.append(patch.mean(axis=0))
        if len(axes) == 3:
            break
    return axes, offsets, centers


def _cube_quaternion(axes):
    if len(axes) < 2:
        # 单可见面不能确定绕该面法向的旋转。 / One face cannot determine rotation about its normal.
        return (1.0, 0.0, 0.0, 0.0)
    x, y = axes[:2]
    y = y - (x @ y) * x
    y /= np.linalg.norm(y)
    basis = np.column_stack((x, y, np.cross(x, y)))
    # 立方体轴允许置换和反号，选择旋转角最小的右手等价表示。
    # Cube axes admit signed permutations. Maximize trace among right-handed representatives.
    best, best_trace = basis, -np.inf
    for order in permutations(range(3)):
        rotation = basis[:, order].copy()
        diagonal = np.diag(rotation).copy()
        rotation *= np.where(diagonal < 0, -1, 1)
        if np.linalg.det(rotation) < 0:
            rotation[:, np.argmin(np.abs(diagonal))] *= -1
        trace = np.trace(rotation)
        if trace > best_trace:
            best, best_trace = rotation, trace
    w = np.sqrt(1 + best_trace) / 2
    return (float(w), float((best[2, 1] - best[1, 2]) / (4 * w)),
            float((best[0, 2] - best[2, 0]) / (4 * w)), float((best[1, 0] - best[0, 1]) / (4 * w)))


def _footprint_constraint(cloud, axis, minimum, maximum):
    lo, hi = np.percentile(cloud @ axis, [0.5, 99.5])
    return (lo + hi) / 2 if minimum <= hi - lo <= maximum else None


def masked_cube_pose(mask: np.ndarray, depth: np.ndarray, cam: CameraModel, side: float,
                     surface_estimate: np.ndarray) -> Pose | None:
    """Intersect measured face constraints, using a supported footprint for missing axes.

    用实测平面解方块中心；缺少约束的方向须有足够的可见轮廓。
    """
    mask = np.asarray(mask, dtype=bool)
    if not np.isfinite(side) or side <= 0 or mask.shape != depth.shape:
        return None
    ys, xs = np.nonzero(mask)
    z = depth[ys, xs].astype(float)
    valid = np.isfinite(z) & (z > 0)
    if not valid.any():
        return None
    median_z = np.median(z[valid])
    valid &= np.abs(z - median_z) <= side
    xs, ys, z = xs[valid], ys[valid], z[valid]
    expected = (side * cam.fx / median_z) ** 2

    # 中心差分的四邻域须同时位于掩码内，并避开深度跳变。
    # Use centered differences only in the mask interior and away from depth discontinuities.
    h, w = depth.shape
    interior = (xs > 0) & (xs < w - 1) & (ys > 0) & (ys < h - 1)
    x, y = xs[interior], ys[interior]
    interior = mask[y, x - 1] & mask[y, x + 1] & mask[y - 1, x] & mask[y + 1, x]
    x, y = x[interior], y[interior]
    if len(x) < 8:
        return None
    neighbors = np.array([depth[y, x - 1], depth[y, x + 1], depth[y - 1, x], depth[y + 1, x], depth[y, x]],
                         dtype=float)
    smooth = np.isfinite(neighbors).all(axis=0) & (neighbors > 0).all(axis=0) & (np.ptp(neighbors, axis=0) < 0.35 * side)
    x, y, neighbors = x[smooth], y[smooth], neighbors[:, smooth]
    if len(x) < 8:
        return None
    project = cam.backproject_points
    dx = project(x + 1, y, neighbors[1]) - project(x - 1, y, neighbors[0])
    dy = project(x, y + 1, neighbors[3]) - project(x, y - 1, neighbors[2])
    points = project(x, y, neighbors[4])
    normals = np.cross(dx, dy)
    lengths = np.linalg.norm(normals, axis=1)
    nonzero = lengths > 1e-10
    points, normals = points[nonzero], normals[nonzero] / lengths[nonzero, None]
    normals[np.sum(normals * (np.asarray(cam.pos) - points), axis=1) < 0] *= -1
    axes, offsets, centers = _visible_planes(points, normals, expected, side)
    if not axes:
        return None
    quat = _cube_quaternion(axes)
    cloud = project(xs, ys, z)
    if len(axes) == 2:
        edge = np.cross(axes[0], axes[1])
        edge /= np.linalg.norm(edge)
        midpoint = _footprint_constraint(cloud, edge, 0.82 * side, 1.15 * side)
        if midpoint is None:
            return None
        axes.append(edge)
        offsets.append(midpoint)
    elif len(axes) == 1:
        normal = axes[0]
        view = np.asarray(cam.pos) - centers[0]
        view /= np.linalg.norm(view)
        if len(xs) < 0.82 * expected * max(0.15, float(normal @ view)):
            return None
        tangent = np.eye(3)[np.argmin(np.abs(normal))]
        tangent -= (tangent @ normal) * normal
        tangent /= np.linalg.norm(tangent)
        for axis in (tangent, np.cross(normal, tangent)):
            midpoint = _footprint_constraint(cloud, axis, 0.84 * side, 1.48 * side)
            if midpoint is None:
                return None
            axes.append(axis)
            offsets.append(midpoint)
    center = np.linalg.solve(np.asarray(axes), np.asarray(offsets))
    if np.linalg.norm(center - surface_estimate) > 0.9 * side:
        return None
    return Pose(pos=tuple(float(v) for v in center), quat=quat)
