#python
'''
Modo -> Fusion exporter -- the parts that do not need Modo.

Everything in here is plain Python so it can be tested outside of Modo:
matrix decomposition, euler conversion for Fusion's rotation orders, the
Modo camera model (film fit, film offset, lens distortion) and the writer
for Fusion's .setting / .comp text format.

Conventions
-----------
Matrices are 4x4 nested lists in column vector form: p' = M * p, the
translation sits in the last column. Lengths are metres, as in Modo.

Modo's camera, measured against renders from Modo 16.1 and 17:

* The visible part of the film back is picked by Film Fit:
  horizontal keeps apertureX, vertical keeps apertureY, fill keeps the side
  that makes the gate cover the frame, overscan the side that keeps the whole
  gate inside the frame. The other side follows the frame aspect.
* Film offset moves that window across the film plane, in metres.
* Lens distortion maps a rendered (distorted) film position r_d to the
  pinhole position r_u = r_d * (1 + k * (r_d / (h / 2))^2), where h is the
  visible film height and r is measured from the optical axis (so the film
  offset moves the distortion centre too).
'''

import math


INCH = 0.0254
FUSION_ORDERS = ('XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX')


class ExportError(Exception):
    pass


# ---------------------------------------------------------------------------
# small matrix helpers
# ---------------------------------------------------------------------------
def mat_identity():
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def mat_mul(a, b):
    n = len(a)
    return [[sum(a[r][k] * b[k][c] for k in range(n)) for c in range(n)]
            for r in range(n)]


def mat_transpose(m):
    return [list(row) for row in zip(*m)]


def mat_apply(m, p):
    x, y, z = p
    return tuple(m[r][0] * x + m[r][1] * y + m[r][2] * z + m[r][3]
                 for r in range(3))


def _rot_axis(axis, degrees):
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    if axis == 'X':
        return [[1, 0, 0], [0, c, -s], [0, s, c]]
    if axis == 'Y':
        return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def rotation_matrix(angles, order):
    '''3x3 rotation for euler angles (degrees, x/y/z) applied in `order`:
    'XYZ' rotates about X first, then Y, then Z (R = Rz * Ry * Rx).'''
    by_axis = dict(zip('XYZ', angles))
    r = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for axis in order:
        r = mat_mul(_rot_axis(axis, by_axis[axis]), r)
    return r


def compose(translate, angles, scale, order):
    '''4x4 matrix from TRS, the way Fusion's Transform3DOp builds it.'''
    r = rotation_matrix(angles, order)
    m = mat_identity()
    for row in range(3):
        for col in range(3):
            m[row][col] = r[row][col] * scale[col]
        m[row][3] = translate[row]
    return m


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def decompose(m):
    '''Split a 4x4 matrix into translation, rotation (3x3) and scale.

    Returns (t, r, s, shear) where shear is the largest off axis dot
    product between the scaled axes. Fusion's transform has no shear, so a
    non zero value means the result can only approximate the matrix
    (non uniform scale under a rotated parent).'''
    t = (m[0][3], m[1][3], m[2][3])
    cols = [[m[row][col] for row in range(3)] for col in range(3)]
    s = [math.sqrt(sum(v * v for v in c)) for c in cols]
    if min(s) < 1e-12:
        raise ExportError('degenerate transform (zero scale)')
    axes = [[v / s[i] for v in cols[i]] for i in range(3)]
    shear = max(abs(sum(a * b for a, b in zip(axes[i], axes[j])))
                for i, j in ((0, 1), (0, 2), (1, 2)))
    # Gram-Schmidt so the rotation is orthonormal even with a little shear
    x = axes[0]
    y = axes[1]
    d = sum(a * b for a, b in zip(x, y))
    y = [b - d * a for a, b in zip(x, y)]
    n = math.sqrt(sum(v * v for v in y))
    y = [v / n for v in y]
    z = [x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2],
         x[0] * y[1] - x[1] * y[0]]
    r = [[x[i], y[i], z[i]] for i in range(3)]
    # a mirrored matrix: fold the flip into the X scale
    if _det3([[m[row][col] for col in range(3)] for row in range(3)]) < 0:
        s[0] = -s[0]
    return t, r, tuple(s), shear


def euler_from_matrix(r, order):
    '''Euler angles (degrees, returned as x, y, z) such that
    rotation_matrix(angles, order) == r.'''
    order = order.upper()
    if order not in FUSION_ORDERS:
        raise ExportError('unknown rotation order %r' % order)
    i, j, k = ('XYZ'.index(a) for a in order)
    # sign of the permutation: +1 for cyclic orders (XYZ, YZX, ZXY)
    parity = 1.0 if (j - i) % 3 == 1 else -1.0
    # R = Rk * Rj * Ri. The standard extraction for that product:
    sy = -parity * r[k][i]
    cy = math.hypot(r[i][i], r[j][i])
    b = math.atan2(sy, cy)
    if cy > 1e-9:
        a = math.atan2(parity * r[k][j], r[k][k])
        c = math.atan2(parity * r[j][i], r[i][i])
    else:
        # gimbal lock: put everything into the first rotation
        c = 0.0
        a = math.atan2(-parity * r[j][k], r[j][j])
    out = [0.0, 0.0, 0.0]
    out[i] = math.degrees(a)
    out[j] = math.degrees(b)
    out[k] = math.degrees(c)
    return tuple(out)


def _closest_angle(value, reference):
    return value + 360.0 * round((reference - value) / 360.0)


def unwrap_euler(angles, previous, order):
    '''Pick the equivalent of `angles` that is closest to `previous`, so an
    animation never pops by 360 degrees or flips through the alternative
    solution. `angles` and `previous` are (x, y, z) in degrees.'''
    if previous is None:
        return tuple(angles)
    i, j, k = ('XYZ'.index(a) for a in order.upper())
    alt = list(angles)
    alt[i] += 180.0
    alt[j] = 180.0 - alt[j]
    alt[k] += 180.0
    best = None
    for cand in (angles, alt):
        cand = [_closest_angle(v, p) for v, p in zip(cand, previous)]
        cost = sum((v - p) ** 2 for v, p in zip(cand, previous))
        if best is None or cost < best[0]:
            best = (cost, cand)
    return tuple(best[1])


# ---------------------------------------------------------------------------
# Modo camera model
# ---------------------------------------------------------------------------
FILM_FITS = ('fill', 'horizontal', 'vertical', 'overscan')


def visible_film(aperture_x, aperture_y, film_fit, res_x, res_y,
                 pixel_aspect=1.0):
    '''The part of Modo's film back that ends up in the frame (metres).'''
    if res_x <= 0 or res_y <= 0:
        raise ExportError('invalid frame size %sx%s' % (res_x, res_y))
    frame_aspect = float(res_x) * pixel_aspect / float(res_y)
    gate_aspect = aperture_x / aperture_y
    fit = str(film_fit).lower()
    if fit in ('horizontal', '1'):
        keep_width = True
    elif fit in ('vertical', '2'):
        keep_width = False
    elif fit in ('overscan', '3'):
        keep_width = frame_aspect < gate_aspect
    else:                                   # fill, the default
        keep_width = frame_aspect >= gate_aspect
    if keep_width:
        return aperture_x, aperture_x / frame_aspect
    return aperture_y * frame_aspect, aperture_y


def distortion_overscan(k, offset_x, offset_y, width, height):
    '''How far past the frame (as a factor on the frame size) the pinhole
    image has to reach so that a distorted frame has no empty corners.

    Returns 1.0 for pincushion and no distortion.'''
    if k <= 0.0:
        return 1.0
    half_h = height * 0.5
    need_x = need_y = 1.0
    for cx in (-0.5, 0.5):
        for cy in (-0.5, 0.5):
            # a frame corner, relative to the optical axis
            xd = cx * width + offset_x
            yd = cy * height + offset_y
            f = 1.0 + k * (xd * xd + yd * yd) / (half_h * half_h)
            xu, yu = xd * f, yd * f
            # back to frame centred coordinates
            need_x = max(need_x, abs(xu - offset_x) / (0.5 * width))
            need_y = max(need_y, abs(yu - offset_y) / (0.5 * height))
    return max(need_x, need_y) * 1.02


class Overscan(object):
    '''A pinhole render bigger than the frame by whole pixels on each side,
    with the film back grown by the same proportion.

    Fusion's Renderer3D overscan does not help here (it squeezes the wider
    view into the frame), so the render is made bigger by hand and cropped
    back after the lens distortion.'''

    def __init__(self, scale, res_x, res_y):
        self.crop_x = int(math.ceil(res_x * (max(scale, 1.0) - 1.0) * 0.5))
        self.crop_y = int(math.ceil(res_y * (max(scale, 1.0) - 1.0) * 0.5))
        self.res_x = res_x + 2 * self.crop_x
        self.res_y = res_y + 2 * self.crop_y
        self.grow_x = self.res_x / float(res_x)
        self.grow_y = self.res_y / float(res_y)

    @property
    def active(self):
        return self.crop_x > 0 or self.crop_y > 0


def lens_distort_inputs(k, offset_x, offset_y, width_m, height_m, overscan):
    '''Inputs for Fusion's Lens Distort so it applies Modo's distortion to
    the overscanned pinhole render (measured on Fusion 21):

    * Model "3DE Classic", Mode 0 is exactly Modo's formula; only the
      normalisation differs (3DE: half the film back diagonal, Modo: half
      the visible height), so c2 = k * (diagonal / height)^2.
    * The node quietly clamps Aperture Width to about 3 inches, which skews
      the result for big overscans. Only proportions matter for the
      distortion, so the film back is handed over normalised to 1 inch.
    * Its lens shift is off by a factor of 2.54 (an inch/cm slip), and like
      the camera's it points opposite to Modo's film offset.
    '''
    ap_x = width_m * overscan.grow_x
    ap_y = height_m * overscan.grow_y
    return {
        'Distortion': k * (math.hypot(ap_x, ap_y) / height_m) ** 2,
        'ApertureW': 1.0,
        'ApertureH': ap_y / ap_x,
        'LensShiftX': -offset_x / ap_x * 2.54,
        'LensShiftY': -offset_y / ap_y * 2.54,
    }


# ---------------------------------------------------------------------------
# Fusion .setting / .comp writer
# ---------------------------------------------------------------------------
class FuID(object):
    def __init__(self, name):
        self.name = name


class Raw(object):
    '''A pre formatted Lua expression.'''
    def __init__(self, text):
        self.text = text


def _lua_number(v):
    if isinstance(v, bool):
        return '1' if v else '0'
    if isinstance(v, int):
        return str(v)
    if v != v or v in (float('inf'), float('-inf')):
        raise ExportError('cannot write %r to Fusion' % v)
    text = repr(float(v))
    if text.endswith('.0'):
        text = text[:-2]
    return text


def _lua_string(s):
    s = str(s).replace('\\', '\\\\').replace('"', '\\"')
    s = s.replace('\n', '\\n').replace('\r', '\\r')
    return '"%s"' % s


def _lua_key(k):
    if isinstance(k, (int, float)) and not isinstance(k, bool):
        return '[%s]' % _lua_number(k)
    k = str(k)
    if k.replace('_', 'a').isalnum() and not k[0].isdigit():
        return k
    return '[%s]' % _lua_string(k)


def to_lua(value, indent=0):
    pad = '\t' * indent
    inner = '\t' * (indent + 1)
    if isinstance(value, Raw):
        return value.text
    if isinstance(value, FuID):
        return 'FuID { %s }' % _lua_string(value.name)
    if isinstance(value, (bool, int, float)):
        return _lua_number(value)
    if isinstance(value, str):
        return _lua_string(value)
    if isinstance(value, (list, tuple)):
        if all(isinstance(v, (int, float)) for v in value) and len(value) <= 4:
            return '{ %s }' % ', '.join(_lua_number(v) for v in value)
        body = ''.join('%s%s,\n' % (inner, to_lua(v, indent + 1))
                       for v in value)
        return '{\n%s%s}' % (body, pad)
    if isinstance(value, Table):
        head = (value.prefix + ' ') if value.prefix else ''
        if not value.items:
            return head + '{ }'
        body = ''.join('%s%s = %s,\n' % (inner, _lua_key(k),
                                         to_lua(v, indent + 1))
                       for k, v in value.items)
        return '%s{\n%s%s}' % (head, body, pad)
    if isinstance(value, dict):
        return to_lua(Table(list(value.items())), indent)
    raise ExportError('cannot write %r to Fusion' % (value,))


class Table(object):
    '''An ordered Lua table, optionally prefixed by a constructor name
    such as `Camera3D` or `ordered()`.'''
    def __init__(self, items=None, prefix=''):
        self.items = list(items or [])
        self.prefix = prefix

    def add(self, key, value):
        self.items.append((key, value))
        return self


def is_constant(values, tolerance=1e-9):
    first = values[0]
    return all(abs(v - first) <= tolerance * max(1.0, abs(first))
               for v in values)


class FusionDoc(object):
    '''Collects tools and writes them as a .setting or .comp.'''

    def __init__(self):
        self.tools = []          # (name, Table)
        self.names = set()

    def unique_name(self, base):
        clean = ''.join(ch if ch.isalnum() or ch == '_' else '_'
                        for ch in str(base)) or 'Item'
        if clean[0].isdigit():
            clean = '_' + clean
        name = clean
        n = 1
        while name in self.names:
            n += 1
            name = '%s_%d' % (clean, n)
        self.names.add(name)
        return name

    def add_tool(self, name, tool_id, pos=None):
        inputs = Table()
        tool = Table(prefix=tool_id)
        tool.add('NameSet', True)
        tool.add('Inputs', inputs)
        if pos is not None:
            tool.add('ViewInfo', Table([('Pos', (float(pos[0]),
                                                 float(pos[1])))],
                                       prefix='OperatorInfo'))
        self.tools.append((name, tool))
        return inputs

    def set_value(self, inputs, input_id, value):
        inputs.add(input_id, Table([('Value', value)], prefix='Input'))

    def connect(self, inputs, input_id, source_tool, output='Output'):
        inputs.add(input_id, Table([('SourceOp', source_tool),
                                    ('Source', output)], prefix='Input'))

    def set_animated(self, inputs, tool_name, input_id, frames, values,
                     color=(204, 204, 204)):
        '''Constant values go in as a plain value, anything that moves gets
        a spline with a linear key on every frame.'''
        if is_constant(values):
            self.set_value(inputs, input_id, values[0])
            return
        short = input_id.split('.')[-1]
        if input_id.startswith('Transform3DOp.'):
            short = input_id.split('.')[-2] + input_id.split('.')[-1]
        spline = self.unique_name('%s%s' % (tool_name, short))
        keys = Table()
        for f, v in zip(frames, values):
            keys.add(f, Raw('{ %s, Flags = { Linear = true } }'
                            % _lua_number(v)))
        tool = Table(prefix='BezierSpline')
        tool.add('SplineColor', Table([('Red', color[0]),
                                       ('Green', color[1]),
                                       ('Blue', color[2])]))
        tool.add('NameSet', True)
        tool.add('KeyFrames', keys)
        self.tools.append((spline, tool))
        inputs.add(input_id, Table([('SourceOp', spline),
                                    ('Source', 'Value')], prefix='Input'))

    def _tools_table(self):
        return Table(self.tools, prefix='ordered()')

    def setting_text(self, active=None):
        root = Table([('Tools', self._tools_table())])
        if active:
            root.add('ActiveTool', active)
        return to_lua(root) + '\n'

    def comp_text(self, start, end, fps, width, height, pixel_aspect=1.0,
                  active=None):
        attrs = Table([
            ('CurrentTime', start),
            ('RenderRange', (start, end)),
            ('GlobalRange', (start, end)),
            ('CurrentID', len(self.tools) + 1),
            ('PlaybackUpdateMode', 0),
            ('Version', 'Fusion Studio 21'),
            ('SavedOutputs', 0),
            ('HeldTools', 0),
            ('DisabledTools', 0),
            ('LockedTools', 0),
            ('AudioOffset', 0),
            ('Resumable', True),
            ('OutputClips', Table()),
            ('Tools', self._tools_table()),
            ('Frames', Table()),
            ('Prefs', Table([('Comp', Table([
                ('FrameFormat', Table([
                    ('Name', 'Modo Export'),
                    ('Width', int(width)),
                    ('Height', int(height)),
                    ('Rate', float(fps)),
                    ('AspectX', float(pixel_aspect)),
                    ('AspectY', 1.0),
                    ('GuideRatio', float(width) * pixel_aspect
                     / float(height)),
                ])),
                ('Unsorted', Table([('GlobalStart', start),
                                    ('GlobalEnd', end)])),
            ]))])),
        ], prefix='Composition')
        if active:
            attrs.add('ActiveTool', active)
        return to_lua(attrs) + '\n'


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------
def write_obj(path, points, polygons, uvs=None, name='mesh'):
    '''Minimal Wavefront OBJ: points [(x,y,z)], polygons [[i,...]] (0 based)
    and optionally per polygon vertex uvs [[(u,v),...]] parallel to
    `polygons`. Fusion's FBX Mesh 3D reads it 1:1, no unit conversion.'''
    with open(path, 'w') as f:
        f.write('# exported from Modo for Fusion\n')
        f.write('o %s\n' % name)
        for p in points:
            f.write('v %.9g %.9g %.9g\n' % tuple(p))
        vt_index = 1
        lines = []
        for n, poly in enumerate(polygons):
            puv = uvs[n] if uvs else None
            if puv and len(puv) == len(poly) and all(t is not None
                                                      for t in puv):
                for uv in puv:
                    f.write('vt %.9g %.9g\n' % tuple(uv))
                refs = ['%d/%d' % (i + 1, vt_index + c)
                        for c, i in enumerate(poly)]
                vt_index += len(poly)
            else:
                refs = ['%d' % (i + 1) for i in poly]
            lines.append('f %s\n' % ' '.join(refs))
        f.writelines(lines)


# ---------------------------------------------------------------------------
# scene -> Fusion nodes
# ---------------------------------------------------------------------------
class CameraFrame(object):
    '''One frame of a Modo camera, already evaluated.'''

    __slots__ = ('matrix', 'focal', 'aperture_x', 'aperture_y', 'offset_x',
                 'offset_y', 'film_fit', 'distort', 'focus', 'res_x',
                 'res_y', 'pixel_aspect')

    def __init__(self, **kw):
        for key in self.__slots__:
            setattr(self, key, kw.get(key))


class SceneData(object):
    '''What the Modo side collects: frame numbers, and per item a list of
    samples parallel to `frames`.'''

    def __init__(self, frames, fps):
        self.frames = list(frames)
        self.fps = float(fps)
        self.cameras = []       # (name, [CameraFrame])
        self.meshes = []        # (name, obj_path, [matrix])
        self.locators = []      # (name, [matrix])
        self.render_camera = None
        self.notes = []


def _euler_track(matrices, order, notes, name, keep_scale=True):
    '''Per frame translate / rotate / scale lists, euler filtered.'''
    tx, ty, tz, rx, ry, rz, sx, sy, sz = ([] for _ in range(9))
    previous = None
    worst_shear = 0.0
    for m in matrices:
        t, r, s, shear = decompose(m)
        worst_shear = max(worst_shear, shear)
        angles = unwrap_euler(euler_from_matrix(r, order), previous, order)
        previous = angles
        for lst, v in zip((tx, ty, tz, rx, ry, rz), tuple(t) + angles):
            lst.append(v)
        if not keep_scale:
            s = (1.0, 1.0, 1.0)
        for lst, v in zip((sx, sy, sz), s):
            lst.append(v)
    if worst_shear > 1e-4:
        notes.append('%s: its world transform is sheared (non uniform scale '
                     'under a rotated parent); Fusion can only approximate '
                     'it' % name)
    return (tx, ty, tz), (rx, ry, rz), (sx, sy, sz)


TRANSFORM_COLORS = {'X': (250, 59, 49), 'Y': (252, 206, 47),
                    'Z': (69, 200, 240)}


def _set_transform(doc, inputs, tool, frames, track, order, with_scale):
    (t, r, s) = track
    for axis, vals in zip('XYZ', t):
        doc.set_animated(inputs, tool, 'Transform3DOp.Translate.' + axis,
                         frames, vals, TRANSFORM_COLORS[axis])
    doc.set_value(inputs, 'Transform3DOp.Rotate.RotOrder', FuID(order))
    for axis, vals in zip('XYZ', r):
        doc.set_animated(inputs, tool, 'Transform3DOp.Rotate.' + axis,
                         frames, vals, TRANSFORM_COLORS[axis])
    if with_scale:
        uniform = all(is_constant([a, b, c]) for a, b, c in zip(*s))
        if not uniform:
            doc.set_value(inputs, 'Transform3DOp.ScaleLock', 0)
        for axis, vals in zip('XYZ', s):
            if uniform and axis != 'X':
                continue
            doc.set_animated(inputs, tool, 'Transform3DOp.Scale.' + axis,
                             frames, vals, TRANSFORM_COLORS[axis])


class BuildOptions(object):
    def __init__(self, order='ZXY', frame_offset=0, lens=True):
        self.order = order
        self.frame_offset = int(frame_offset)
        self.lens = lens


def build(scene, options):
    '''Turn SceneData into a FusionDoc. Returns (doc, info) where info holds
    the frame range and format for a .comp.'''
    doc = FusionDoc()
    frames = [f + options.frame_offset for f in scene.frames]
    notes = scene.notes
    order = options.order
    col = 0
    merge_inputs = []
    render_info = None

    # -- geometry and locators ------------------------------------------
    for name, obj_path, matrices in scene.meshes:
        tool = doc.unique_name(name)
        inputs = doc.add_tool(tool, 'SurfaceFBXMesh', (col * 110, -66))
        doc.set_value(inputs, 'ImportFile', obj_path)
        track = _euler_track(matrices, order, notes, name)
        _set_transform(doc, inputs, tool, frames, track, order, True)
        merge_inputs.append(tool)
        col += 1
    for name, matrices in scene.locators:
        tool = doc.unique_name(name)
        inputs = doc.add_tool(tool, 'Locator3D', (col * 110, -66))
        track = _euler_track(matrices, order, notes, name)
        _set_transform(doc, inputs, tool, frames, track, order, True)
        merge_inputs.append(tool)
        col += 1

    # -- cameras ---------------------------------------------------------
    cam_tools = []
    for name, samples in scene.cameras:
        tool = doc.unique_name(name)
        first = samples[0]
        res_x, res_y = int(first.res_x), int(first.res_y)
        pa = float(first.pixel_aspect or 1.0)
        windows = [visible_film(s.aperture_x, s.aperture_y, s.film_fit,
                                s.res_x, s.res_y, s.pixel_aspect or 1.0)
                   for s in samples]
        if any((int(s.res_x), int(s.res_y)) != (res_x, res_y)
               for s in samples):
            notes.append('%s: the frame size changes during the shot, the '
                         'first frame size is used' % name)
        track = _euler_track([s.matrix for s in samples], order, notes, name,
                             keep_scale=False)

        def camera_inputs(inputs, tool_name, grow_x=1.0, grow_y=1.0):
            _set_transform(doc, inputs, tool_name, frames, track, order,
                           False)
            doc.set_animated(inputs, tool_name, 'FLength', frames,
                             [s.focal * 1000.0 for s in samples])
            doc.set_value(inputs, 'FilmGate', FuID('User'))
            doc.set_animated(inputs, tool_name, 'ApertureW', frames,
                             [w * grow_x / INCH for w, h in windows])
            doc.set_animated(inputs, tool_name, 'ApertureH', frames,
                             [h * grow_y / INCH for w, h in windows])
            # the aperture already has the frame's aspect, so the gate fit
            # cannot reinterpret it
            doc.set_value(inputs, 'ResolutionGateFit', FuID('Width'))
            doc.set_animated(inputs, tool_name, 'LensShiftX', frames,
                             [-s.offset_x / (w * grow_x)
                              for s, (w, h) in zip(samples, windows)])
            doc.set_animated(inputs, tool_name, 'LensShiftY', frames,
                             [-s.offset_y / (h * grow_y)
                              for s, (w, h) in zip(samples, windows)])
            doc.set_animated(inputs, tool_name, 'PlaneOfFocus', frames,
                             [s.focus for s in samples])

        inputs = doc.add_tool(tool, 'Camera3D', (col * 110, -66))
        camera_inputs(inputs, tool)
        merge_inputs.append(tool)
        col += 1

        distort = [float(s.distort or 0.0) for s in samples]
        lens = options.lens and any(abs(k) > 1e-9 for k in distort)
        if lens:
            scale = max(distortion_overscan(k, s.offset_x, s.offset_y, w, h)
                        for k, s, (w, h) in zip(distort, samples, windows))
            ovs = Overscan(scale, res_x, res_y)
        else:
            ovs = Overscan(1.0, res_x, res_y)
        render_cam = tool
        if ovs.active:
            render_cam = doc.unique_name(tool + '_Overscan')
            inputs = doc.add_tool(render_cam, 'Camera3D', (col * 110, -66))
            camera_inputs(inputs, render_cam, ovs.grow_x, ovs.grow_y)
            doc.set_value(inputs, 'ImagePlaneEnabled', 0)
            merge_inputs.append(render_cam)
            col += 1
        cam_tools.append((name, tool, render_cam, res_x, res_y, pa, lens,
                          ovs, samples, windows, distort))
        if name == scene.render_camera or render_info is None:
            render_info = (res_x, res_y, pa)

    # -- merge, renderers, lens ------------------------------------------
    merge = doc.unique_name('ModoScene')
    inputs = doc.add_tool(merge, 'Merge3D', (0, 33))
    for n, src in enumerate(merge_inputs):
        doc.connect(inputs, 'SceneInput%d' % (n + 1), src)

    row = 0
    for (name, tool, render_cam, res_x, res_y, pa, lens, ovs, samples,
         windows, distort) in cam_tools:
        y = 99 + row * 66
        rname = doc.unique_name(tool + '_Render')
        inputs = doc.add_tool(rname, 'Renderer3D', (110, y))
        doc.connect(inputs, 'SceneInput', merge)
        doc.set_value(inputs, 'CameraSelector', FuID(render_cam))
        doc.set_value(inputs, 'Width', ovs.res_x)
        doc.set_value(inputs, 'Height', ovs.res_y)
        if abs(pa - 1.0) > 1e-6:
            doc.set_value(inputs, 'PixelAspect', (pa, 1.0))
        last = rname
        if lens:
            lname = doc.unique_name(tool + '_Lens')
            inputs = doc.add_tool(lname, 'LensDistort', (220, y))
            doc.connect(inputs, 'Input', last)
            doc.set_value(inputs, 'Mode', 0)
            doc.set_value(inputs, 'Model', FuID('DEClassicLDModel'))
            doc.set_value(inputs, 'FilmGate', FuID('User'))
            doc.set_value(inputs, 'ResolutionGateFit', FuID('Width'))
            per_frame = [lens_distort_inputs(k, s.offset_x, s.offset_y, w, h,
                                             ovs)
                         for k, s, (w, h) in zip(distort, samples, windows)]
            doc.set_animated(inputs, lname, 'DEClassicLDModel.Distortion',
                             frames, [p['Distortion'] for p in per_frame])
            for key in ('ApertureW', 'ApertureH', 'LensShiftX', 'LensShiftY'):
                doc.set_animated(inputs, lname, key, frames,
                                 [p[key] for p in per_frame])
            last = lname
        if ovs.active:
            cname = doc.unique_name(tool + '_Crop')
            inputs = doc.add_tool(cname, 'Crop', (330, y))
            doc.connect(inputs, 'Input', last)
            doc.set_value(inputs, 'XOffset', ovs.crop_x)
            doc.set_value(inputs, 'YOffset', ovs.crop_y)
            doc.set_value(inputs, 'XSize', res_x)
            doc.set_value(inputs, 'YSize', res_y)
            last = cname
        row += 1

    info = {
        'start': frames[0],
        'end': frames[-1],
        'fps': scene.fps,
        'width': render_info[0] if render_info else 1920,
        'height': render_info[1] if render_info else 1080,
        'pixel_aspect': render_info[2] if render_info else 1.0,
        'active': merge,
    }
    return doc, info
