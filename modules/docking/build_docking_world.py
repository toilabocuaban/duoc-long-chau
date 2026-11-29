"""3D scene of Module 1 only: truck yard, 11 dock doors, dock crew and hand pallet jacks, the even-pallet inbound
buffers and the odd-pallet conveyor feed spots. Same assemblies and CAD positions as the full factory
(build_world.py), without the 9-level store and the 4-floor building. Writes modules/docking/docking.sdf."""
import argparse
import math

from docking_common import DEFAULT_CONFIG, SDF_PATH, WORLD, load_config

import dock_flow as DF            # noqa: E402
import truck_scene as TS          # noqa: E402
from sdf_parts import box, merge_boxes, HIDDEN_Z, HIDDEN_BELOW, CAMERA_FAR_CLIP   # noqa: E402

BLUE = '.035 .24 .68 1'
parts = []


def model(name, xyz, visuals):
    yaw = xyz[3] if len(xyz) > 3 else 0
    z = HIDDEN_Z if xyz[2] < HIDDEN_BELOW else xyz[2]
    parts.append(f'<model name="{name}"><static>true</static><pose>{xyz[0]} {xyz[1]} {z} 0 0 {yaw}</pose>'
                 f'<link name="body">' + ''.join(visuals) + '</link></model>')


def pallet_deck():
    """Plastic pallet deck, identical to build_world.pallet_deck."""
    v = []
    for a in range(9): v.append(box(f'deckrib{a}', 0, (a - 4) * .115, .13, 1.2, .085, .04, BLUE))
    for a in range(9): v.append(box(f'crossrib{a}', (a - 4) * .14, 0, .12, .055, 1, .04, BLUE))
    for a in [-.58, .58]: v.append(box(f'rimx{a}', a, 0, .125, .04, 1, .05, BLUE))
    for a in [-.48, .48]: v.append(box(f'rimy{a}', 0, a, .125, 1.2, .04, .05, BLUE))
    for a in [-.51, 0, .51]:
        for b in [-.4, 0, .4]: v.append(box(f'foot{a}_{b}', a, b, .055, .16, .12, .11, BLUE))
    return v


def build(c):
    parts.clear()
    floor = [box('ground', -22, -3.0, -.12, 76, 14.4, .2, '.48 .51 .53 1'),
             box('truck_yard', -22, -22.11, -TS.DECK - .10, 76, 23.78, .20, '.28 .30 .32 1'),
             box('dock_retaining_face', -26, -10.20, -.6, 52, .08, 1.10, '.52 .54 .56 1')]
    for x in range(-58, 15, 4):
        floor.append(box(f'jointx{x}', x, -3.0, -.015, .012, 14.4, .004, '.38 .41 .42 1'))
    # Internal corridors used by the hand pallet jacks (dock_flow.transfer: y=-5.35 out, y=-4.15 back).
    for y, col in ((-5.35, '.86 .70 .19 1'), (-4.15, '.86 .70 .19 1')):
        floor.append(box(f'corridor{y}', -22, y, .004, 72, .08, .008, col))
    # Buffer pads: green = even inbound buffer (Module 2), orange = odd conveyor feed (Module 3).
    for k, s in enumerate(c['inbound_pickup_slots']):
        floor.append(box(f'even_pad{k}', s[0], s[1], .004, 1.05, 1.30, .008, '.16 .55 .32 1'))
    for k, s in enumerate(c['loose_pallet_spots']):
        floor.append(box(f'odd_pad{k}', s[0], s[1], .004, 1.30, 1.10, .008, '.90 .45 .10 1'))
    floor.append(box('north_wall_hint', -22, 4.2, .6, 76, .12, 1.2, '.64 .67 .69 1'))
    model('docking_site', (0, 0, 0), merge_boxes('docking_site', floor))
    TS.add_scene(c, model)
    DF.scene(c, model, pallet_deck)
    n = max(1, int(c.get('loose_cartons_per_pallet', 30)))
    even_h = float((c.get('pallet_size') or [1.2, 1.0, 1.4])[2])
    odd_h = float((c.get('odd_pallet_size') or [1.2, 1.0, 1.7])[2])
    even_mesh = DF._build_loaded_pallet_mesh('dk_even_loaded', pallet_deck, n, even_h, wrapped=True)
    odd_mesh = DF._build_loaded_pallet_mesh('dk_odd_loaded', pallet_deck, n, odd_h, wrapped=False)
    for k, s in enumerate(c['inbound_pickup_slots']):
        model(f'dk_even_buf_{k}', (s[0], s[1], -5, s[3] if len(s) > 3 else 0), even_mesh)
    for k, s in enumerate(c['loose_pallet_spots']):
        model(f'dk_odd_buf_{k}', (s[0], s[1], -5, 0), odd_mesh)

    # Camera south of the yard, looking north over the doors towards the buffers.
    cx, cy, cz, tx, ty = -22.0, -29.0, 30.0, -22.0, -6.0
    pitch = math.atan2(cz, ty - cy)
    header = f'''<?xml version="1.0"?><sdf version="1.9"><world name="{WORLD}">
<physics name="physics" type="ignored"><max_step_size>0.05</max_step_size><real_time_factor>1</real_time_factor></physics>
<plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
<plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
<plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
<scene><ambient>.55 .55 .55 1</ambient><background>.72 .76 .80 1</background><shadows>false</shadows></scene>
<light name="sun" type="directional"><pose>0 0 30 0 0 0</pose><diffuse>.9 .9 .9 1</diffuse><direction>-.3 .2 -1</direction><cast_shadows>false</cast_shadows></light>
<gui fullscreen="false"><plugin filename="MinimalScene" name="3D View"><gz-gui><title>Module 1 - Docking</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">docked</property></gz-gui><engine>ogre</engine><scene>scene</scene><ambient_light>.55 .55 .55</ambient_light><background_color>.72 .76 .80</background_color><camera_pose>{cx} {cy} {cz} 0 {pitch:.4f} {math.pi / 2:.4f}</camera_pose><camera_clip><near>0.1</near><far>{CAMERA_FAR_CLIP}</far></camera_clip></plugin>{''.join(f'<plugin filename="{f}" name="{n}"><gz-gui><property type="string" key="state">docked_collapsed</property></gz-gui></plugin>' for f, n in (('GzSceneManager', 'Scene Manager'), ('CameraTracking', 'Camera Tracking'), ('InteractiveViewControl', 'View control'), ('WorldStats', 'World stats')))}<plugin filename="WorldControl" name="World control"/></gui>
'''
    SDF_PATH.write_text(header + ''.join(parts) + '</world></sdf>', encoding='utf-8')
    return len(parts)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=str(DEFAULT_CONFIG))
    cfg, _ = load_config(ap.parse_args().config)
    print(f'Generated {SDF_PATH.name}: {build(cfg)} models')
