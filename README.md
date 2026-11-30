# Modo → Fusion exporter

Bakes Modo cameras, rigid meshes, mesh instances and locators into Blackmagic
Fusion, so a Fusion 3D render lines up with the Modo render to the pixel.
Lens distortion and film offset come across too.

Tested with Modo 16.1v9 and Modo 17 against Fusion Studio 21. Every
conversion below was measured by rendering dot grids in both applications.
The exported camera matches Modo to within about 0.05 px, both with and
without lens distortion.

## Install

Clone or copy this repository into Modo's user kits folder as `fusion_export`
and restart Modo:

* Linux: `~/.luxology/Kits/fusion_export`
* Windows: `%APPDATA%\Luxology\Kits\fusion_export`
* macOS: `~/Library/Application Support/Luxology/Kits/fusion_export`

For example, on Linux:

    git clone https://github.com/SreckoM/modo-fusion-export ~/.luxology/Kits/fusion_export

Linux is where it was developed and tested. Windows and macOS should work
because the kit is plain Python, but haven't been tried.

### Starting the exporter

The exporter's options live in a small popover. Open it from any of these:

* **Command line** (the field at the bottom of the Modo window, or the
  **Command History** palette): type

      attr.formPopover {81463500101:sheet}

* **A key:** **System ▸ Input Editor**, pick a key, and assign that same
  command to it.
* **A button:** in **System ▸ Form Editor**, add a command control with that
  command to any toolbar or form.

`fusion.export` on its own skips the popover: it uses the current options and
opens a file browser.

If you also use my wwTools kit, **Fusion...** appears in its popover (the
**ww** button in the mode bar, top right).

## Use

1. Select what you want: the camera, plus the meshes and locators, or a
   group locator above them (children are included). If no camera is
   selected, the render camera is used. **Items: All** exports every camera,
   mesh and instance in the scene instead.
2. **Fusion ▸ Export to Fusion...** and pick a `.comp` file name.
3. You get:
   * `shot.comp`, a complete comp with the frame range, frame size and fps
     set. Open it in Fusion.
   * `shot.setting`, the same nodes to drop into an existing comp. Drag it
     into the Node editor, or open it in a text editor, copy everything and
     paste into Fusion.
   * `shot_geo/*.obj`, one OBJ per mesh in its own local space, with UVs.

Every frame of the range gets a linear key. The default range is the
timeline, so with a 1001–1100 shot the Fusion keys sit on 1001–1100. Use
**Frame Offset** to shift them.

From the command line or a script:

    fusion.export filename:{/path/shot.comp} items:SELECTED first:1001 last:1100 frameOffset:0 geometry:OBJ lens:true output:BOTH rotOrder:ZXY

## What you get in Fusion

| Node | What it is |
|---|---|
| `<camera>` (Camera3D) | The Modo camera: world-space transform, focal length, film back, film offset (as lens shift), focus distance. Use it for viewing, projections and so on. |
| `<mesh>` (FBX Mesh 3D) | The OBJ with the item's world-space animation. Instances point at the same OBJ. |
| `<locator>` (Locator3D) | Locators and group locators, for attaching things. |
| `ModoScene` (Merge3D) | Everything above. |
| `<camera>_Render` (Renderer3D) | Renders through the camera at Modo's frame size. |
| `<camera>_Overscan`, `_Lens`, `_Crop` | Only when the Modo camera has Lens Distortion (see below). |

## Why this matches when FBX and Alembic didn't

* **Film back and fit.** Modo's Film Fit (Fill / Horizontal / Vertical /
  Overscan) and the frame aspect are resolved into the film window that is
  actually visible. That window goes to Fusion with Gate Fit = Width and the
  frame's exact aspect, so Fusion has nothing left to reinterpret.
* **Film offset.** Converted to Fusion's lens shift, in apertures and with
  the opposite sign.
* **Transforms.** Every item is sampled as an evaluated world matrix on every
  frame. Parents, pivots, constraints and rigs are baked in, and rotation
  orders don't matter. The Euler angles are filtered so they never flip or
  jump 360°.
* **Units.** Metres on both sides, with no 100× FBX scale and no unit
  conversion on import.
* **Time.** Keys are placed on Modo's own frame numbers.

## Lens distortion

Modo's Lens Distortion turns out to be

    r_undistorted = r_distorted × (1 + k × (r_distorted / (h/2))²)

where `k` is the camera's Distortion value, `h` is the visible film height,
and `r` is measured from the optical axis (so the film offset moves the
centre). Fusion's **Lens Distort**, using the 3DE Classic model in Mode 0,
applies exactly that once `k` is rescaled to its diagonal normalisation.
Three Fusion quirks are handled for you:

* Renderer3D's own overscan squeezes the wider view into the frame, so it
  can't supply the extra picture that barrel distortion needs. The exporter
  adds a second camera, `<camera>_Overscan`, with the same animation and a
  bigger film back. It renders a larger frame, which `<camera>_Crop` cuts back
  to the Modo frame size after distortion.
* Lens Distort quietly clamps Aperture Width at about 3 inches, so the film
  back is handed to it normalised to 1 inch. Only proportions matter for
  distortion.
* Lens Distort's lens shift is off by a factor of 2.54, which the exporter
  compensates.

To undistort a Modo render instead, for example to comp on an undistorted
plate, copy `<camera>_Lens` and set its Mode to Undistort.

## Limits

* Meshes are exported as rigid objects (the mesh at the first frame, plus
  animation). For deforming meshes, export the geometry as Alembic from Modo
  and use this camera with it.
* Subdivision surfaces are written as their cage. Freeze them first if Fusion
  should see the smooth surface.
* Lens squeeze, film roll and the camera's own overscan setting are not
  exported; the exporter warns about them. Orthographic and spherical
  cameras are skipped.
* Pixel aspect is passed on to Fusion but has not been measured against Modo
  renders.
* Octane cameras: only Modo's own camera channels are read. Octane's lens
  distortion settings (`oc_*`) are not exported.

## Files

* `lxserv/fusion_export_core.py` contains the math and the Fusion writer,
  with no Modo dependencies.
* `lxserv/fusion_export_cmds.py` contains the Modo commands.
* `tests/test_core.py` runs with `python3 tests/test_core.py`.

## License

MIT, see [LICENSE](LICENSE).
