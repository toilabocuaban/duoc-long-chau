"""Shared pieces of the 3D views of Modules 2-4 (Module 1 has its own engine and scene, see modules/docking).

Each module scene is a subset of warehouse.sdf, the scene of the full factory (build_world.py): the models are copied
verbatim (same names, poses, meshes), so the module scenes can be merged back later without any coordinate change.
The world keeps the name "warehouse" because controller.py addresses its Gazebo services by that name; every module
opens its scene on a Gazebo partition of its own (GZ_PARTITION=module_<name>), so it never meets the full model.
"""
import asyncio
import re
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FULL = ROOT / 'warehouse.sdf'
# Same rebuild rule as run.sh: warehouse.sdf is regenerated when one of its sources is newer.
SOURCES = ['config.json', 'build_world.py', 'cad_scene.py', 'equipment_visuals.py', 'four_floor_scene.py', 'four_floor_layout.json',
           'sdf_parts.py', 'loose_goods.py', 'truck_scene.py', 'dock_layout.json', 'dock_flow.py']
MODEL_RE = r'(<model name="([^"]+)">.*?</model>)'


def full_scene():
    stale = not FULL.exists() or any((ROOT / s).exists() and (ROOT / s).stat().st_mtime > FULL.stat().st_mtime for s in SOURCES)
    if stale or re.search(r'<uri>[A-Za-z]:[\\/]', FULL.read_text(encoding='utf-8', errors='ignore')[:2_000_000]):
        print('Dựng lại warehouse.sdf của mô hình tổng (build_world.py)...', flush=True)
        # warehouse.sdf is the drawing as is: the layout counts of a module run (MO_PHONG_BO_TRI) are not baked in,
        # the module scene builders add / drop those models themselves.
        env = {k: v for k, v in __import__('os').environ.items() if k != 'MO_PHONG_BO_TRI'}
        subprocess.run([sys.executable, 'build_world.py'], cwd=ROOT, check=True, env=env)
    return FULL.read_text(encoding='utf-8')


def models(text):
    """[(model xml, name)] of a scene."""
    return re.findall(MODEL_RE, text, flags=re.S)


def model_with(xml, name, pose):
    """Copy of a model's xml under another name and pose (x, y, z, yaw)."""
    xml = re.sub(r'<model name="[^"]+">', f'<model name="{name}">', xml, count=1)
    return re.sub(r'<pose>[^<]*</pose>', f'<pose>{pose[0]} {pose[1]} {pose[2]} 0 0 {pose[3] if len(pose) > 3 else 0}</pose>', xml, count=1)


def write_world(path, title, camera_pose, model_xml):
    from sdf_parts import CAMERA_FAR_CLIP
    plugins = ''.join(f'<plugin filename="{f}" name="{n}"><gz-gui><property type="string" key="state">docked_collapsed</property></gz-gui></plugin>'
                      for f, n in (('GzSceneManager', 'Scene Manager'), ('CameraTracking', 'Camera Tracking'),
                                   ('InteractiveViewControl', 'View control'), ('WorldStats', 'World stats')))
    header = f'''<?xml version="1.0"?><sdf version="1.9"><world name="warehouse">
<physics name="physics" type="ignored"><max_step_size>0.05</max_step_size><real_time_factor>1</real_time_factor></physics>
<plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
<plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
<plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
<scene><ambient>.55 .55 .55 1</ambient><background>.72 .76 .80 1</background><shadows>false</shadows></scene>
<light name="sun" type="directional"><pose>0 0 40 0 0 0</pose><diffuse>.9 .9 .9 1</diffuse><direction>-.3 .2 -1</direction><cast_shadows>false</cast_shadows></light>
<gui fullscreen="false"><plugin filename="MinimalScene" name="3D View"><gz-gui><title>{title}</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">docked</property></gz-gui><engine>ogre</engine><scene>scene</scene><ambient_light>.55 .55 .55</ambient_light><background_color>.72 .76 .80</background_color><camera_pose>{' '.join(f'{v:g}' for v in camera_pose)}</camera_pose><camera_clip><near>0.1</near><far>{CAMERA_FAR_CLIP}</far></camera_clip></plugin>{plugins}<plugin filename="WorldControl" name="World control"/></gui>
'''
    Path(path).write_text(header + ''.join(model_xml) + '</world></sdf>', encoding='utf-8')
    return len(model_xml)


# ---------------------------------------------------------------- controller side (python3 run_<module>.py --view)
def install_flush_filter(K, adjust=None):
    """Send only poses of models that exist in the module scene; adjust(name, pose) may change a pose (e.g. hide)."""
    original = K._flush_tx

    def flush(batch):
        if not K.ENTITY_IDS:
            K._load_entity_ids()
        out = {}
        for n, v in batch.items():
            if n in K.ENTITY_IDS:
                out[n] = adjust(n, v) if adjust else v
        return original(out)
    K._flush_tx = flush


async def connect(K):
    """Wait for the scene (world warehouse on this partition), then send the initial pose of every model in it."""
    for _ in range(120):
        try:
            K._load_entity_ids()
        except Exception:  # noqa: BLE001
            pass
        if K.ENTITY_IDS:
            print(f'  Gazebo sẵn sàng: {len(K.ENTITY_IDS)} model', flush=True)
            K.last_tx_poses.clear()
            K._flush_tx({n: v for n, v in K.poses.items()})
            return
        await asyncio.sleep(1.0)
    raise RuntimeError('Không kết nối được Gazebo (world warehouse)')


def stop_on_signals():
    """The run-*.sh scripts stop a view run with SIGTERM when the Gazebo window is closed (a background job ignores SIGINT)."""
    def stop(*_):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)


def is_view_stop(exc, view):
    return isinstance(exc, KeyboardInterrupt) or (view and isinstance(exc, RuntimeError) and 'Gazebo' in str(exc))
