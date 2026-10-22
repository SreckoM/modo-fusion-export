#python
'''
Modo -> Fusion exporter -- commands

    fusion.export [filename] [items] [range] [first] [last] [frameOffset]
                  [geometry] [lens] [output] [rotOrder]
    fusion.items       [SELECTED|ALL|?]
    fusion.range       [TIMELINE|SCENE|RENDER|?]
    fusion.frameOffset [int|?]
    fusion.geometry    [OBJ|NONE|?]
    fusion.lens        [on|off|?]
    fusion.output      [BOTH|COMP|SETTING|?]
    fusion.rotOrder    [XYZ|XZY|YXZ|YZX|ZXY|ZYX|?]

Cameras, meshes, mesh instances and locators are baked in world space on
every frame, so parenting, pivots, constraints and rigs all come across as
plain keyframes. Meshes are written once, in their own local space, as OBJ.

Works in Modo 16.1 (Python 3.9) and Modo 17 (Python 3.10).
'''

import json
import os
import tempfile
import traceback

import lx
import lxifc
import lxu.command
import modo

import fusion_export_core as core


PREFS_FILE = 'fusion_export_prefs.json'

ITEMS_ITEMS = [
    ('SELECTED', 'Selected items (and their children)'),
    ('ALL', 'All cameras, meshes and instances'),
]
RANGE_ITEMS = [
    ('TIMELINE', 'Timeline range'),
    ('SCENE', 'Scene range'),
    ('RENDER', 'Render frame range'),
]
GEOMETRY_ITEMS = [
    ('OBJ', 'Write meshes as OBJ'),
    ('NONE', 'Transforms only'),
]
OUTPUT_ITEMS = [
    ('BOTH', '.comp and .setting'),
    ('COMP', '.comp only'),
    ('SETTING', '.setting only (paste into a comp)'),
]
ORDER_ITEMS = [(o, o) for o in core.FUSION_ORDERS]

DEFAULTS = {
    'items': 'SELECTED',
    'range': 'TIMELINE',
    'frameOffset': 0,
    'geometry': 'OBJ',
    'lens': True,
    'output': 'BOTH',
    'rotOrder': 'ZXY',
    'lastFile': '',
}

VALID = {
    'items': [i[0] for i in ITEMS_ITEMS],
    'range': [i[0] for i in RANGE_ITEMS],
    'geometry': [i[0] for i in GEOMETRY_ITEMS],
    'output': [i[0] for i in OUTPUT_ITEMS],
    'rotOrder': [i[0] for i in ORDER_ITEMS],
}

MESH_TYPES = ('mesh',)
INSTANCE_TYPES = ('meshInst',)
LOCATOR_TYPES = ('locator', 'groupLocator')
CAMERA_TYPES = ('camera',)


def _log(msg):
    lx.out('Fusion export: %s' % msg)


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
def _prefs_path():
    for alias in ('user', 'temp'):
        try:
            base = lx.eval('query platformservice path.path ? %s' % alias)
            if base and os.path.isdir(base):
                return os.path.join(base, PREFS_FILE)
        except Exception:
            pass
    return os.path.join(tempfile.gettempdir(), PREFS_FILE)


def _prefs_read():
    try:
        with open(_prefs_path(), 'r') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def prefs_get(key):
    value = _prefs_read().get(key, DEFAULTS.get(key))
    allowed = VALID.get(key)
    if value is None or (allowed and value not in allowed):
        return DEFAULTS.get(key)
    return value


def prefs_set(key, value):
    data = _prefs_read()
    data[key] = value
    try:
        with open(_prefs_path(), 'w') as f:
            json.dump(data, f, indent=2)
    except Exception as exc:
        _log('could not store settings (%s)' % exc)


class _PopupHints(lxifc.UIValueHints):
    def __init__(self, items):
        self._items = items

    def uiv_Flags(self):
        return lx.symbol.fVALHINT_POPUPS

    def uiv_PopCount(self):
        return len(self._items)

    def uiv_PopUserName(self, index):
        return self._items[index][1]

    def uiv_PopInternalName(self, index):
        return self._items[index][0]


class _Setting(lxu.command.BasicCommand):
    '''One queryable command per setting, for the popover.'''

    KEY = None
    ITEMS = None
    INTEGER = False

    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        if self.ITEMS:
            self.dyna_Add('value', lx.symbol.sTYPE_STRING)
        elif self.INTEGER:
            self.dyna_Add('value', lx.symbol.sTYPE_INTEGER)
        else:
            self.dyna_Add('value', lx.symbol.sTYPE_BOOLEAN)
        self.basic_SetFlags(0, lx.symbol.fCMDARG_OPTIONAL
                            | lx.symbol.fCMDARG_QUERY)

    def cmd_Flags(self):
        return lx.symbol.fCMD_UI

    def arg_UIValueHints(self, index):
        if index == 0 and self.ITEMS:
            return _PopupHints(self.ITEMS)
        return None

    def basic_Execute(self, msg, flags):
        if self.dyna_IsSet(0):
            if self.ITEMS:
                value = self.dyna_String(0)
                valid = [i[0] for i in self.ITEMS]
                if value not in valid:
                    _log('%s: unknown value %r (expected one of %s)'
                         % (self.KEY, value, ', '.join(valid)))
                    return
            elif self.INTEGER:
                value = int(self.dyna_Int(0))
            else:
                value = bool(self.dyna_Bool(0))
        elif self.ITEMS or self.INTEGER:
            return
        else:
            value = not bool(prefs_get(self.KEY))
        prefs_set(self.KEY, value)

    def cmd_Query(self, index, vaQuery):
        try:
            if index == 0:
                va = lx.object.ValueArray()
                va.set(vaQuery)
                value = prefs_get(self.KEY)
                if self.ITEMS:
                    va.AddString(str(value))
                elif self.INTEGER:
                    va.AddInt(int(value))
                else:
                    va.AddInt(1 if value else 0)
        except Exception:
            pass
        return lx.result.OK


class ItemsSetting(_Setting):
    KEY = 'items'
    ITEMS = ITEMS_ITEMS


class RangeSetting(_Setting):
    KEY = 'range'
    ITEMS = RANGE_ITEMS


class FrameOffsetSetting(_Setting):
    KEY = 'frameOffset'
    INTEGER = True


class GeometrySetting(_Setting):
    KEY = 'geometry'
    ITEMS = GEOMETRY_ITEMS


class LensSetting(_Setting):
    KEY = 'lens'


class OutputSetting(_Setting):
    KEY = 'output'
    ITEMS = OUTPUT_ITEMS


class RotOrderSetting(_Setting):
    KEY = 'rotOrder'
    ITEMS = ORDER_ITEMS


# ---------------------------------------------------------------------------
# reading the scene
# ---------------------------------------------------------------------------
def _internal(item):
    '''The lx.object.Item behind a modo.Item.'''
    return getattr(item, 'internalItem', None) or item._item


class Evaluator(object):
    '''Evaluated channel reads, one ChannelRead per time.'''

    def __init__(self, scene):
        first = None
        for item in scene.items():
            first = _internal(item)
            break
        if first is None:
            raise core.ExportError('the scene is empty')
        self._scene = lx.object.Scene(first.Context())
        self._time = None
        self._read = None

    def at(self, time):
        if time != self._time:
            self._read = self._scene.Channels(None, time)
            self._time = time
        return self._read

    def world_matrix(self, item, time):
        it = _internal(item)
        read = self.at(time)
        mat = lx.object.Matrix(read.ValueObj(it,
                                             it.ChannelLookup('worldMatrix')))
        rows = mat.Get4()
        # Modo hands out row vector matrices (translation in the last row)
        return [[rows[c][r] for c in range(4)] for r in range(4)]

    def double(self, item, name, time, default=0.0):
        it = _internal(item)
        try:
            index = it.ChannelLookup(name)
        except Exception:
            return default
        return self.at(time).Double(it, index)

    def integer(self, item, name, time, default=0):
        it = _internal(item)
        try:
            index = it.ChannelLookup(name)
        except Exception:
            return default
        return self.at(time).Integer(it, index)

    def text(self, item, name, time, default=''):
        it = _internal(item)
        try:
            index = it.ChannelLookup(name)
            return str(self.at(time).EncodedInt(it, index))
        except Exception:
            pass
        try:
            return str(item.channel(name).get(time=time))
        except Exception:
            return default


def _render_item(scene):
    try:
        item = scene.renderItem
        if item is not None:
            return item
    except Exception:
        pass
    try:
        items = list(scene.items('polyRender'))
        if items:
            return items[0]
    except Exception:
        pass
    return None


def _render_camera(scene):
    try:
        cam = scene.renderCamera
        if cam is not None:
            return cam
    except Exception:
        pass
    try:
        index = int(_render_item(scene).channel('cameraIndex').get())
        cams = list(scene.cameras)
        if 0 <= index < len(cams):
            return cams[index]
    except Exception:
        pass
    cams = list(scene.cameras)
    return cams[0] if cams else None


def frame_range(scene, mode):
    '''Inclusive frame range for the chosen mode.'''
    fps = float(scene.fps)
    if mode == 'RENDER':
        render = _render_item(scene)
        if render is not None:
            try:
                return (int(render.channel('first').get()),
                        int(render.channel('last').get()))
            except Exception:
                pass
    sc = scene.sceneItem
    keys = ('sceneS', 'sceneE') if mode == 'SCENE' else ('currentS',
                                                          'currentE')
    start = float(sc.channel(keys[0]).get())
    end = float(sc.channel(keys[1]).get())
    return int(round(start * fps)), int(round(end * fps))


def _collect_items(scene, mode):
    '''(cameras, meshes, instances, locators) to export.'''
    if mode == 'ALL':
        pool = list(scene.items())
    else:
        pool = []
        seen = set()
        for item in scene.selected:
            for it in [item] + list(_descendants(item)):
                if it.id not in seen:
                    seen.add(it.id)
                    pool.append(it)
    cams, meshes, insts, locs = [], [], [], []
    for item in pool:
        itype = item.type
        if itype in CAMERA_TYPES:
            cams.append(item)
        elif itype in MESH_TYPES:
            meshes.append(item)
        elif itype in INSTANCE_TYPES:
            insts.append(item)
        elif itype in LOCATOR_TYPES and mode != 'ALL':
            locs.append(item)
    if not cams:
        cam = _render_camera(scene)
        if cam is not None:
            cams.append(cam)
    return cams, meshes, insts, locs


def _descendants(item):
    try:
        return item.children(recursive=True)
    except Exception:
        return []


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------
POLY_TYPES = ('FACE', 'SUBD', 'PSUB')


def _poly_type_codes():
    codes = {}
    for name in POLY_TYPES:
        sym = getattr(lx.symbol, 'iPTYP_' + name, None)
        if sym is not None:
            codes[sym] = name
    return codes


def _uv_maps(mesh):
    '''Names of the UV maps on a mesh. Enumerating maps on Modo 17 fails on
    an unnamed internal map, so every step is guarded.'''
    names = []
    accessor = mesh.MeshMapAccessor()

    class Visitor(lxifc.Visitor):
        def vis_Evaluate(self):
            try:
                if accessor.Type() == lx.symbol.i_VMAP_TEXTUREUV:
                    name = accessor.Name()
                    if name:
                        names.append(name)
            except Exception:
                pass

    try:
        accessor.FilterByType(lx.symbol.i_VMAP_TEXTUREUV)
    except Exception:
        pass
    try:
        accessor.Enumerate(lx.symbol.iMARK_ANY, Visitor(), 0)
    except Exception:
        pass
    return names


def read_mesh(evaluator, item, time):
    '''Points (local space), polygons and per polygon vertex UVs of the
    evaluated mesh at `time`. Returns (points, polygons, uvs, stats).'''
    it = _internal(item)
    read = evaluator.at(time)
    value = read.ValueObj(it, it.ChannelLookup(lx.symbol.sICHAN_MESH_MESH))
    try:
        mesh = lx.object.Mesh(lx.object.MeshFilter(value).Generate())
    except Exception:
        mesh = lx.object.Mesh(value)

    points = []
    index_of = {}
    pnt = mesh.PointAccessor()
    for i in range(mesh.PointCount()):
        pnt.SelectByIndex(i)
        index_of[pnt.ID()] = i
        points.append(tuple(pnt.Pos()))

    uv_names = _uv_maps(mesh)
    uv_id = None
    if uv_names:
        mm = mesh.MeshMapAccessor()
        try:
            mm.SelectByName(lx.symbol.i_VMAP_TEXTUREUV, uv_names[0])
            uv_id = mm.ID()
        except Exception:
            uv_id = None

    codes = _poly_type_codes()
    stats = {'skipped': 0, 'subd': 0, 'uv': uv_names[0] if uv_names else None}
    polygons, uvs = [], []
    pol = mesh.PolygonAccessor()
    storage = lx.object.storage('f', 2)
    for i in range(mesh.PolygonCount()):
        pol.SelectByIndex(i)
        kind = codes.get(pol.Type())
        count = pol.VertexCount()
        if kind is None or count < 3:
            stats['skipped'] += 1
            continue
        if kind != 'FACE':
            stats['subd'] += 1
        ids = [pol.VertexByIndex(v) for v in range(count)]
        polygons.append([index_of[p] for p in ids])
        if uv_id is not None:
            face_uv = []
            for p in ids:
                if pol.MapEvaluate(uv_id, p, storage):
                    face_uv.append(tuple(storage.get()))
                else:
                    face_uv.append(None)
            uvs.append(face_uv)
    return points, polygons, (uvs if uv_id is not None else None), stats


def _instance_source(item):
    '''The mesh a mesh instance points at.'''
    for graph in ('meshInst', 'source'):
        try:
            for src in item.itemGraph(graph).reverse():
                if src.type in MESH_TYPES:
                    return src
            for src in item.itemGraph(graph).forward():
                if src.type in MESH_TYPES:
                    return src
        except Exception:
            continue
    return None


def _safe_file_name(name):
    keep = ''.join(c if c.isalnum() or c in '-_.' else '_' for c in name)
    return keep.strip('.') or 'mesh'


# ---------------------------------------------------------------------------
# fusion.export
# ---------------------------------------------------------------------------
ARGS = ('filename', 'items', 'range', 'first', 'last', 'frameOffset',
        'geometry', 'lens', 'output', 'rotOrder')


def export(path, items_mode, range_mode, first, last, frame_offset, geometry,
           lens, output, order):
    '''Does the work. Returns a list of written files.'''
    scene = modo.Scene()
    ev = Evaluator(scene)
    fps = float(scene.fps)
    if first is None or last is None:
        first, last = frame_range(scene, range_mode)
    if last < first:
        raise core.ExportError('empty frame range %d - %d' % (first, last))
    frames = list(range(first, last + 1))
    times = [f / fps for f in frames]

    cams, meshes, insts, locs = _collect_items(scene, items_mode)
    if not (cams or meshes or insts or locs):
        raise core.ExportError('nothing to export: select a camera, meshes '
                               'or locators')

    base, ext = os.path.splitext(path)
    if ext.lower() not in ('.comp', '.setting'):
        base = path
    folder = os.path.dirname(os.path.abspath(base))
    stem = os.path.basename(base)
    data = core.SceneData(frames, fps)

    # -- render settings -----------------------------------------------
    render = _render_item(scene)
    res_x = int(render.channel('resX').get()) if render else 1920
    res_y = int(render.channel('resY').get()) if render else 1080
    pa = float(render.channel('pAspect').get()) if render else 1.0
    if abs(pa - 1.0) > 1e-6:
        data.notes.append('pixel aspect %.4f is passed on to Fusion but has '
                          'not been verified against Modo renders' % pa)
    render_cam = _render_camera(scene)
    data.render_camera = render_cam.name if render_cam else None

    # -- cameras ---------------------------------------------------------
    for cam in cams:
        proj = ev.text(cam, 'projType', times[0], 'persp')
        if proj not in ('persp', '0'):
            data.notes.append('%s: %s projection is not supported, skipped'
                              % (cam.name, proj))
            continue
        for chan, default, what in (('squeeze', 1.0, 'lens squeeze'),
                                    ('filmRoll', 0.0, 'film roll'),
                                    ('overscan', 1.0, 'camera overscan')):
            value = ev.double(cam, chan, times[0], default)
            if abs(value - default) > 1e-6:
                data.notes.append('%s: %s (%g) is not exported'
                                  % (cam.name, what, value))
        cres_x, cres_y = res_x, res_y
        if ev.integer(cam, 'resOverride', times[0], 0):
            cres_x = ev.integer(cam, 'resX', times[0], res_x)
            cres_y = ev.integer(cam, 'resY', times[0], res_y)
        samples = []
        for t in times:
            samples.append(core.CameraFrame(
                matrix=ev.world_matrix(cam, t),
                focal=ev.double(cam, 'focalLen', t, 0.05),
                aperture_x=ev.double(cam, 'apertureX', t, 0.036),
                aperture_y=ev.double(cam, 'apertureY', t, 0.024),
                offset_x=ev.double(cam, 'offsetX', t),
                offset_y=ev.double(cam, 'offsetY', t),
                film_fit=ev.text(cam, 'filmFit', t, 'fill'),
                distort=ev.double(cam, 'distort', t),
                focus=ev.double(cam, 'focusDist', t, 4.0),
                res_x=cres_x, res_y=cres_y, pixel_aspect=pa))
        data.cameras.append((cam.name, samples))

    # -- geometry --------------------------------------------------------
    written = []
    geo_dir = os.path.join(folder, stem + '_geo')
    obj_for = {}

    def obj_path(mesh_item):
        if mesh_item.id in obj_for:
            return obj_for[mesh_item.id]
        if geometry != 'OBJ':
            obj_for[mesh_item.id] = ''
            return ''
        if not os.path.isdir(geo_dir):
            os.makedirs(geo_dir)
        name = _safe_file_name(mesh_item.name)
        target = os.path.join(geo_dir, name + '.obj')
        n = 1
        while target in obj_for.values():
            n += 1
            target = os.path.join(geo_dir, '%s_%d.obj' % (name, n))
        points, polygons, uvs, stats = read_mesh(ev, mesh_item, times[0])
        core.write_obj(target, points, polygons, uvs, name)
        written.append(target)
        _log('%s: %d points, %d polygons%s -> %s'
             % (mesh_item.name, len(points), len(polygons),
                ', UVs from %r' % stats['uv'] if stats['uv'] else ', no UVs',
                target))
        if stats['subd']:
            data.notes.append('%s: %d subdivision polygons written as their '
                              'cage. Freeze the mesh first if Fusion should '
                              'see the smooth surface.'
                              % (mesh_item.name, stats['subd']))
        if stats['skipped']:
            data.notes.append('%s: %d curves/points/lines skipped'
                              % (mesh_item.name, stats['skipped']))
        obj_for[mesh_item.id] = target
        return target

    for mesh in meshes:
        data.meshes.append((mesh.name, obj_path(mesh),
                            [ev.world_matrix(mesh, t) for t in times]))
    for inst in insts:
        src = _instance_source(inst)
        if src is None:
            data.notes.append('%s: could not find the source mesh of this '
                              'instance, exported as a locator' % inst.name)
            data.locators.append((inst.name,
                                  [ev.world_matrix(inst, t) for t in times]))
            continue
        data.meshes.append((inst.name, obj_path(src),
                            [ev.world_matrix(inst, t) for t in times]))
    for loc in locs:
        data.locators.append((loc.name,
                              [ev.world_matrix(loc, t) for t in times]))

    # -- write -----------------------------------------------------------
    opts = core.BuildOptions(order=order, frame_offset=frame_offset,
                             lens=lens)
    doc, info = core.build(data, opts)
    if output in ('BOTH', 'SETTING'):
        target = os.path.join(folder, stem + '.setting')
        with open(target, 'w') as f:
            f.write(doc.setting_text(info['active']))
        written.append(target)
    if output in ('BOTH', 'COMP'):
        target = os.path.join(folder, stem + '.comp')
        with open(target, 'w') as f:
            f.write(doc.comp_text(info['start'], info['end'], info['fps'],
                                  info['width'], info['height'],
                                  info['pixel_aspect'], info['active']))
        written.append(target)

    for note in data.notes:
        _log(note)
    _log('frames %d - %d at %g fps (Fusion %d - %d), %d camera(s), '
         '%d mesh(es), %d locator(s)'
         % (first, last, fps, info['start'], info['end'], len(data.cameras),
            len(data.meshes), len(data.locators)))
    return written, data.notes


class ExportFusion(lxu.command.BasicCommand):

    def __init__(self):
        lxu.command.BasicCommand.__init__(self)
        filepath = getattr(lx.symbol, 'sTYPE_FILEPATH',
                           lx.symbol.sTYPE_STRING)
        self.dyna_Add('filename', filepath)
        self.dyna_Add('items', lx.symbol.sTYPE_STRING)
        self.dyna_Add('range', lx.symbol.sTYPE_STRING)
        self.dyna_Add('first', lx.symbol.sTYPE_INTEGER)
        self.dyna_Add('last', lx.symbol.sTYPE_INTEGER)
        self.dyna_Add('frameOffset', lx.symbol.sTYPE_INTEGER)
        self.dyna_Add('geometry', lx.symbol.sTYPE_STRING)
        self.dyna_Add('lens', lx.symbol.sTYPE_BOOLEAN)
        self.dyna_Add('output', lx.symbol.sTYPE_STRING)
        self.dyna_Add('rotOrder', lx.symbol.sTYPE_STRING)
        for index in range(len(ARGS)):
            self.basic_SetFlags(index, lx.symbol.fCMDARG_OPTIONAL)

    def cmd_Flags(self):
        # reads the scene and writes files, nothing to undo
        return lx.symbol.fCMD_UI

    def basic_Enable(self, msg):
        return True

    def arg_UIValueHints(self, index):
        items = {1: ITEMS_ITEMS, 2: RANGE_ITEMS, 6: GEOMETRY_ITEMS,
                 8: OUTPUT_ITEMS, 9: ORDER_ITEMS}.get(index)
        return _PopupHints(items) if items else None

    def _ask_for_file(self):
        '''Save dialog, starting at the last export if its folder still
        exists. Returns None when cancelled.'''
        start = prefs_get('lastFile') or None
        if start and not os.path.isdir(os.path.dirname(start)):
            start = None
        # a save dialog needs `ext`, Modo indexes it per file type
        return modo.dialogs.customFile(
            'fileSave', 'Export to Fusion', ('fusionComp',),
            ('Fusion Composition',), ext=('comp',), path=start)

    def _opt(self, index, key, kind):
        if self.dyna_IsSet(index):
            if kind == 'str':
                return self.dyna_String(index)
            if kind == 'int':
                return int(self.dyna_Int(index))
            if kind == 'bool':
                return bool(self.dyna_Bool(index))
        return prefs_get(key)

    def basic_Execute(self, msg, flags):
        if self.dyna_IsSet(0):
            path = self.dyna_String(0)
        else:
            try:
                path = self._ask_for_file()
            except Exception as exc:
                _log(traceback.format_exc())
                self._fail('could not open the save dialog: %s' % exc)
                return
        if not path:
            return
        first = int(self.dyna_Int(3)) if self.dyna_IsSet(3) else None
        last = int(self.dyna_Int(4)) if self.dyna_IsSet(4) else None
        try:
            written, notes = export(
                path,
                str(self._opt(1, 'items', 'str')).upper(),
                str(self._opt(2, 'range', 'str')).upper(),
                first, last,
                self._opt(5, 'frameOffset', 'int'),
                str(self._opt(6, 'geometry', 'str')).upper(),
                self._opt(7, 'lens', 'bool'),
                str(self._opt(8, 'output', 'str')).upper(),
                str(self._opt(9, 'rotOrder', 'str')).upper())
        except core.ExportError as exc:
            self._fail(str(exc))
            return
        except Exception as exc:
            _log(traceback.format_exc())
            self._fail('export failed: %s' % exc)
            return
        prefs_set('lastFile', path)
        for f in written:
            _log('wrote %s' % f)
        if notes:
            try:
                modo.dialogs.alert('Export to Fusion',
                                   'Exported with notes:\n\n- '
                                   + '\n- '.join(notes), dtype='warning')
            except Exception:
                pass

    def _fail(self, message):
        _log(message)
        try:
            modo.dialogs.alert('Export to Fusion', message, dtype='error')
        except Exception:
            pass

    def cmd_Query(self, index, vaQuery):
        lx.notimpl()


lx.bless(ItemsSetting, 'fusion.items')
lx.bless(RangeSetting, 'fusion.range')
lx.bless(FrameOffsetSetting, 'fusion.frameOffset')
lx.bless(GeometrySetting, 'fusion.geometry')
lx.bless(LensSetting, 'fusion.lens')
lx.bless(OutputSetting, 'fusion.output')
lx.bless(RotOrderSetting, 'fusion.rotOrder')
lx.bless(ExportFusion, 'fusion.export')
