"""Independent tabletop end-state contact check. 桌面仿真独立终态接触检查。"""

from __future__ import annotations

from embodied.cognition.world_state import DETACH_ABOVE_OPENING
from embodied.contracts.compute import decode_array
from embodied.control.hal import Observation
from embodied.control.render_worker import DATA_FIELDS


class TabletopReleaseCheck:
    """Recompute active contacts on a copy after scoring. 在位置评分后用状态副本重算有效接触。"""

    def __init__(self, body):
        import mujoco

        self.body = body
        self.model = mujoco.MjModel.from_xml_path(str(body._scene_path))
        self.data = mujoco.MjData(self.model)
        self.cube = self.model.geom("obj_cube_geom").id
        self.floor = self.model.geom("bin_floor").id
        self.fixed = self.model.body("Fixed_Jaw").id
        self.moving = self.model.body("Moving_Jaw").id

    def sample(self, observed: Observation) -> dict:
        import mujoco

        epoch, state = self.body._copy_render_state("side")
        if observed.reference is None or epoch != observed.reference.scene_epoch or state["time"] != observed.t:
            raise ValueError("release contact state differs from the judged scene")
        mujoco.mj_resetData(self.model, self.data)
        for name in DATA_FIELDS:
            target = getattr(self.data, name)
            target[:] = decode_array(state[name], dtype="float64", shape=target.shape)
        self.data.time = observed.t
        mujoco.mj_forward(self.model, self.data)
        peers = set()
        for contact in self.data.contact:
            if contact.efc_address >= 0 and self.cube in (contact.geom1, contact.geom2):
                peers.add(int(contact.geom2 if contact.geom1 == self.cube else contact.geom1))
        bodies = {int(self.model.geom_bodyid[geom]) for geom in peers}
        floor, fixed, moving = self.floor in peers, self.fixed in bodies, self.moving in bodies
        return {"sample_sim_t": observed.t, "cube_z_m": observed.objects["obj_cube"].pos[2],
                "gripper_opening": observed.gripper_opening, "bin_floor_contact": floor,
                "fixed_jaw_contact": fixed, "moving_jaw_contact": moving,
                "released": observed.gripper_opening > DETACH_ABOVE_OPENING and floor and not (fixed or moving)}
