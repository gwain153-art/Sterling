# The 3D room

What builds the room the wall and the phone show. The room itself isn't here and never should be: this repo may be
public. It lives in `data/room/`, which git ignores, and the screens fetch it from the core with the same checks as
everything else. With nothing there, they show Sterling on a plain background and work normally.

| In `data/room/` | |
|---|---|
| `room.json` | the room: its shape, where everything is, and colours. The only one written by hand |
| `room.glb` | the shapes, built from it |
| `light_lamp.png` | how the lamp's light falls in the room, worked out once in plain white |
| `light_rest.png` | the same for the window and the wall screen |

## Changing it

**Moved something?** Change its `pos` in `room.json`. The screens follow within a minute, with nothing to rebuild. Its
shadow stays where it was, so if it moved far, run `./deploy/room.sh` as well.

**New furniture, or a different shape?** Change `room.json`, look at it with `./deploy/room.sh look`, then run
`./deploy/room.sh`.

**Brighter, darker, another angle?** That's `web/shared/look.js`: colours, light, camera and sizes, all in one place.

## room.json

Metres. `x` goes across the room, `y` up, and `z` from the wall the bed's head is on towards the window wall. `pos` is the
middle of a thing and `size` is how big it is along x, y and z. This one is made up:

```json
{
  "height": 3.0,
  "outline": [[0, 0], [5, 0], [5, 4], [0, 4]],
  "window": {"x": [1.5, 3.5], "y": [1.0, 2.2], "wall_z": 4.0, "glass_z": 4.2, "blind_bottom": 1.6},
  "ceiling_light": {"pos": [2.5, 2.8, 2.0], "width": 0.3},
  "items": {
    "bed": {"pos": [3.6, 0.3, 1.2], "size": [1.6, 0.6, 2.0]},
    "desk": {"polygon": [[0, 2.2], [0.8, 2.2], [0.8, 3.8], [0, 3.8]], "top": 0.72, "thick": 0.03},
    "monitor": {"pos": [0.2, 1.3, 3.0], "size": [0.9, 0.5, 0.05], "rot_y": 90},
    "soundbar": {"pos": [2.5, 1.05, 4.05], "size": [0.6, 0.08, 0.1]},
    "radiator": {"pos": [2.5, 0.5, 3.9], "size": [1.4, 0.6, 0.1]}
  }
}
```

- `items` can be a `bed`, `wardrobe`, `chest`, `bookshelf`, `radiator`, `picture`, `soundbar`, `keyboard`, `mouse`,
  `socket`, `tv`, `monitor`, `desk` or `chair`. For a second one, use any name and say which it is with `"kind"`. Each takes a
  few colours and extras: they're the `s.get(...)`s in `furniture.py`, and what each is when left out.
- `faces` (`"+x"`, `"-x"`, `"+z"`, `"-z"`) is which way a thing's front looks, if not away from the nearest wall. `rot_y`
  turns it by degrees instead.
- `style` has the colours of the `walls`, `ceiling`, `carpet` and `skirting`.

These can be added at any time, without building anything:

- `"things": {"light.desk": {"at": [0.4, 0.9, 2.4], "size": 0.2}}` says where a device is, by its Home Assistant name, so it
  can be tapped in the room. `{"piece": "bookshelf"}` puts it on something that's already there. Until then a new device is
  on the dashboard only.
- `"sterling": {"at": [0.4, 0.8, 3.0]}` is where Sterling sits. Otherwise it's on the desk, under the monitor.
- `"camera": {"wall": {"at": [2.6, 2.0, -2.1], "to": [2.4, 1.4, 2.2], "fov": 42}}` is where the wall looks from. `phone` too.

Only what's really connected can be tapped. Furniture is scenery.

## How it works

`build.py` makes the shapes (`furniture.py`, from the tools in `shapes.py`). `cloth.py` drops the duvet and the throw onto
the bed. `bake.py` lights it all in Blender and keeps the result as the two textures, so a screen only has to multiply:
that's why any lamp colour costs the same, and why a small PC can draw it. `web/shared/room.js` draws it.

The tests use an invented room (`core/tests/e2e/invented_room.py`), and one of them fails if a room or a 3D model is ever
committed.
