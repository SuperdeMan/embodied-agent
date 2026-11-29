"""Check the masked cube fit against an independent ray/box intersection.

用独立的射线与方块求交生成深度，验证掩码方块位姿。
"""

import numpy as np

from embodied.cognition.cube_pose import exclude_support_plane
from embodied.cognition.perception import ObjectSpec, PerceptionPipeline
from embodied.control.camera import CameraModel
from embodied.providers.perception import ColorBlobProvider, red_needs_compensation


def _scene(camera, center, rotation, side=0.03):
    direction = np.asarray(camera) - center
    direction /= np.linalg.norm(direction)
    horizontal = np.cross((0, 1, 0), direction)
    horizontal /= np.linalg.norm(horizontal)
    camera_rotation = np.column_stack((horizontal, np.cross(direction, horizontal), direction))
    cam = CameraModel(200, 160, 300.0, 300.0, 99.5, 79.5, tuple(camera), tuple(camera_rotation.ravel()))
    y, x = np.indices((cam.height, cam.width))
    rays = np.stack(((x - cam.cx) / cam.fx, -(y - cam.cy) / cam.fy, -np.ones_like(x)), axis=-1)
    rays = rays @ camera_rotation.T @ rotation
    origin = (np.asarray(camera) - center) @ rotation
    with np.errstate(divide="ignore"):
        lo, hi = (-side / 2 - origin) / rays, (side / 2 - origin) / rays
    front = np.minimum(lo, hi).max(axis=-1)
    back = np.maximum(lo, hi).min(axis=-1)
    mask = (front > 0) & (front <= back)
    depth = np.where(mask, front, 1.0).astype(np.float32)
    rgb = np.zeros((*depth.shape, 3), dtype=np.uint8)
    rgb[mask, 0] = 230
    return rgb, depth, cam


def _rotation(quat):
    w, x, y, z = quat
    return np.array([[1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
                     [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
                     [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)]])


def test_cube_faces_recover_center_and_canonical_rotation_from_pixels():
    xyz = np.array([0.04, -0.12, 0.045])
    quat = np.array([1.0, 0.06, -0.08, 0.18])
    quat /= np.linalg.norm(quat)
    rgb, depth, cam = _scene(xyz + (0.12, -0.13, 0.11), xyz, _rotation(quat))
    sensor = ColorBlobProvider()
    cube = PerceptionPipeline(sensor, {"target": ObjectSpec("color:red", shape="cube")})
    pose = cube.locate(rgb, depth, cam)["target"]
    np.testing.assert_allclose(pose.pos, xyz, atol=0.0003)
    np.testing.assert_allclose(_rotation(pose.quat), _rotation(quat), atol=0.002)
    legacy = PerceptionPipeline(sensor, {"target": ObjectSpec("color:red")})
    assert legacy.locate(rgb, depth, cam)["target"].quat == (1.0, 0.0, 0.0, 0.0)


def test_single_face_requires_a_full_footprint():
    xyz = np.array([0.0, 0.0, 0.015])
    rgb, depth, cam = _scene(xyz + (0, 0, 0.24), xyz, np.eye(3))
    cube = PerceptionPipeline(ColorBlobProvider(), {"target": ObjectSpec("color:red", shape="cube")})
    np.testing.assert_allclose(cube.locate(rgb, depth, cam)["target"].pos, xyz, atol=0.0005)
    rgb[:, :100] = 0
    assert cube.locate(rgb, depth, cam) == {}
    centroid = PerceptionPipeline(ColorBlobProvider(), {"target": ObjectSpec("color:red")})
    assert centroid.locate(rgb, depth, cam)["target"].pos[0] > 0.005


def test_saturated_red_recovers_shadowed_cube_and_rejects_tinted_table():
    xyz = np.array([0.04, -0.12, 0.045])
    rgb, depth, cam = _scene(xyz + (0.12, -0.13, 0.11), xyz, np.eye(3))
    target = rgb[..., 0] > 0
    rgb[:] = (97, 55, 36)
    rgb[target] = (23, 3, 4)
    rgb[target & (np.indices(target.shape)[1] > target.shape[1] // 2)] = (255, 96, 96)
    rgb[:4, :8] = (5, 0, 0)
    detector = ColorBlobProvider()
    detection, = detector.detect(rgb, ["color:deep-red"])
    np.testing.assert_array_equal(detection.mask, target)
    cube = PerceptionPipeline(detector, {"target": ObjectSpec("color:deep-red", shape="cube")})
    np.testing.assert_allclose(cube.locate(rgb, depth, cam)["target"].pos, xyz, atol=0.0005)


def test_support_plane_uses_observed_height_and_preserves_a_cube_face():
    xyz = np.array([0.0, 0.0, 0.145])
    rgb, depth, cam = _scene(xyz + (0, 0, 0.30), xyz, np.eye(3))
    face = rgb[..., 0] > 0
    depth[~face] = 0.315
    tinted = face.copy()
    tinted[62:79, 35:65] = True
    np.testing.assert_array_equal(exclude_support_plane(tinted, depth, cam, 0.03), face)
    blank = np.full_like(depth, np.nan)
    np.testing.assert_array_equal(exclude_support_plane(tinted, blank, cam, 0.03), tinted)


def test_calibrated_neutral_light_and_local_shadow_choose_different_measurements():
    rgb = np.full((96, 96, 3), 190, dtype=np.uint8)
    rgb[28:68, 28:68] = (255, 86, 86)
    assert not red_needs_compensation(rgb)
    rgb[28:68, 28:68] = (28, 4, 4)
    assert red_needs_compensation(rgb)
    rgb[:] = (210, 155, 102)
    assert red_needs_compensation(rgb)
