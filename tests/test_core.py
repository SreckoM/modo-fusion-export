#python
'''
Tests for fusion_export_core.py, outside of Modo.

    python3 tests/test_core.py

The numbers checked against Modo / Fusion behaviour (film fit, distortion,
lens shift) were measured by rendering dot grids in both applications; these
tests keep the code from drifting away from those measurements.
'''

import math
import os
import random
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, 'lxserv'))

import fusion_export_core as core   # noqa: E402


def max_diff(a, b):
    return max(abs(x - y) for ra, rb in zip(a, b) for x, y in zip(ra, rb))


class EulerTests(unittest.TestCase):

    def test_round_trip_all_orders(self):
        rnd = random.Random(1)
        for order in core.FUSION_ORDERS:
            for _ in range(500):
                angles = [rnd.uniform(-180, 180) for _ in range(3)]
                r = core.rotation_matrix(angles, order)
                back = core.euler_from_matrix(r, order)
                self.assertLess(max_diff(r, core.rotation_matrix(back, order)),
                                1e-9)

    def test_gimbal_lock(self):
        for order in core.FUSION_ORDERS:
            angles = [0.0, 0.0, 0.0]
            angles['XYZ'.index(order[0])] = 25.0
            angles['XYZ'.index(order[1])] = 90.0
            angles['XYZ'.index(order[2])] = -40.0
            r = core.rotation_matrix(angles, order)
            back = core.euler_from_matrix(r, order)
            self.assertLess(max_diff(r, core.rotation_matrix(back, order)),
                            1e-9)

    def test_xyz_means_x_first(self):
        # Fusion's XYZ: rotate about X, then Y, then Z
        r = core.rotation_matrix((90, 90, 0), 'XYZ')
        # X first takes +Y to +Z, then Y takes +Z to +X
        y_axis = [r[i][1] for i in range(3)]
        self.assertLess(max(abs(a - b) for a, b in zip(y_axis, (1, 0, 0))),
                        1e-12)

    def test_unwrap_stays_close(self):
        prev = None
        out = []
        for deg in range(0, 721, 15):
            r = core.rotation_matrix((0, deg, 0), 'ZXY')
            prev = core.unwrap_euler(core.euler_from_matrix(r, 'ZXY'), prev,
                                     'ZXY')
            out.append(prev[1])
        self.assertAlmostEqual(out[-1], 720.0, places=6)


class DecomposeTests(unittest.TestCase):

    def test_trs(self):
        m = core.compose((1, 2, 3), (10, -20, 170), (2, 0.5, 1.5), 'ZXY')
        t, r, s, shear = core.decompose(m)
        self.assertEqual(tuple(round(v, 9) for v in t), (1, 2, 3))
        self.assertEqual(tuple(round(v, 9) for v in s), (2, 0.5, 1.5))
        self.assertLess(shear, 1e-9)
        ang = core.euler_from_matrix(r, 'ZXY')
        self.assertLess(max_diff(core.compose(t, ang, s, 'ZXY'), m), 1e-9)


class CameraTests(unittest.TestCase):

    def test_film_fit(self):
        # 36 x 24 gate, 16:9 frame (measured in Modo)
        vf = core.visible_film
        self.assertEqual(vf(0.036, 0.024, 'fill', 960, 540),
                         (0.036, 0.036 / (960 / 540.)))
        self.assertEqual(vf(0.036, 0.024, 'horizontal', 960, 540)[0], 0.036)
        self.assertEqual(vf(0.036, 0.024, 'vertical', 960, 540)[1], 0.024)
        self.assertEqual(vf(0.036, 0.024, 'overscan', 960, 540)[1], 0.024)
        # portrait frame
        self.assertEqual(vf(0.036, 0.024, 'fill', 540, 960)[1], 0.024)
        self.assertEqual(vf(0.036, 0.024, 'horizontal', 540, 960)[0], 0.036)

    def test_overscan_covers_corners(self):
        w, h = 0.036, 0.02025
        for k in (0.05, 0.1, 0.3):
            for off in ((0, 0), (0.003, 0.002), (-0.002, 0.001)):
                scale = core.distortion_overscan(k, off[0], off[1], w, h)
                for cx in (-0.5, 0.5):
                    for cy in (-0.5, 0.5):
                        xd, yd = cx * w + off[0], cy * h + off[1]
                        f = 1 + k * (xd * xd + yd * yd) / (h / 2) ** 2
                        self.assertLessEqual(abs(xd * f - off[0]),
                                             scale * w / 2)
                        self.assertLessEqual(abs(yd * f - off[1]),
                                             scale * h / 2)
        self.assertEqual(core.distortion_overscan(-0.1, 0, 0, w, h), 1.0)

    def test_lens_distort_inputs(self):
        ovs = core.Overscan(1.45, 960, 540)
        p = core.lens_distort_inputs(0.1, 0.003, 0.002, 0.036, 0.02025, ovs)
        self.assertEqual(p['ApertureW'], 1.0)
        ap_x, ap_y = 0.036 * ovs.grow_x, 0.02025 * ovs.grow_y
        self.assertAlmostEqual(p['Distortion'],
                               0.1 * (math.hypot(ap_x, ap_y) / 0.02025) ** 2)
        self.assertAlmostEqual(p['LensShiftX'], -0.003 / ap_x * 2.54)
        self.assertAlmostEqual(p['ApertureH'], ap_y / ap_x)


class WriterTests(unittest.TestCase):

    def test_setting_text(self):
        doc = core.FusionDoc()
        inputs = doc.add_tool('Cam', 'Camera3D', (0, 0))
        doc.set_value(inputs, 'FilmGate', core.FuID('User'))
        doc.set_animated(inputs, 'Cam', 'Transform3DOp.Translate.X',
                         [1001, 1002], [0.5, 1.0])
        doc.set_animated(inputs, 'Cam', 'FLength', [1001, 1002], [35, 35])
        text = doc.setting_text()
        self.assertIn('Cam = Camera3D {', text)
        self.assertIn('FilmGate = Input {', text)
        self.assertIn('Value = FuID { "User" }', text)
        self.assertIn('["Transform3DOp.Translate.X"] = Input {', text)
        self.assertIn('[1002] = { 1, Flags = { Linear = true } }', text)
        # constant channels stay plain values
        self.assertNotIn('CamFLength', text)
        self.assertEqual(text.count('{'), text.count('}'))

    def test_unique_names(self):
        doc = core.FusionDoc()
        self.assertEqual(doc.unique_name('my cam'), 'my_cam')
        self.assertEqual(doc.unique_name('my cam'), 'my_cam_2')
        self.assertEqual(doc.unique_name('1st'), '_1st')

    def test_obj(self):
        path = os.path.join(tempfile.mkdtemp(), 'q.obj')
        core.write_obj(path, [(0, 0, 0), (1, 0, 0), (1, 1, 0)], [[0, 1, 2]],
                       [[(0, 0), (1, 0), (1, 1)]], 'tri')
        with open(path) as f:
            text = f.read()
        self.assertIn('vt 1 1', text)
        self.assertIn('f 1/1 2/2 3/3', text)


class BuildTests(unittest.TestCase):

    def test_build_with_lens(self):
        frames = [1001, 1002, 1003]
        data = core.SceneData(frames, 24)
        ident = core.mat_identity()
        cam = [core.CameraFrame(matrix=core.compose((0, 0, 5), (0, i, 0),
                                                    (1, 1, 1), 'XYZ'),
                                focal=0.035, aperture_x=0.036,
                                aperture_y=0.024, offset_x=0.001,
                                offset_y=0.0, film_fit='fill', distort=0.1,
                                focus=4.0, res_x=960, res_y=540,
                                pixel_aspect=1.0) for i in range(3)]
        data.cameras.append(('shot cam', cam))
        data.meshes.append(('box', '/tmp/box.obj', [ident] * 3))
        doc, info = core.build(data, core.BuildOptions())
        text = doc.setting_text()
        for name in ('shot_cam = Camera3D', 'shot_cam_Overscan = Camera3D',
                     'shot_cam_Lens = LensDistort', 'shot_cam_Crop = Crop',
                     'box = SurfaceFBXMesh', 'ModoScene = Merge3D'):
            self.assertIn(name, text)
        self.assertEqual((info['start'], info['end']), (1001, 1003))
        comp = doc.comp_text(info['start'], info['end'], info['fps'],
                             info['width'], info['height'])
        self.assertTrue(comp.startswith('Composition {'))
        self.assertEqual(comp.count('{'), comp.count('}'))


if __name__ == '__main__':
    unittest.main()
