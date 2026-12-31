# Lampiran DESIGN.md §5.4: bentuk data adegan (versi 1)

Penjelasan untuk `backend/app/media_sandbox/scene/model.py` (bentuk dan batas tiap nilai) dan `rules.py` (nama, jumlah,
ukuran); bila berbeda, kode itu yang berlaku. Teksnya berbahasa Inggris karena sebagian besar menjadi bagian prompt
`director_v2`. Dua percobaan di §5.9 memakai versi 0, tanpa bagian "Additions".

## Format

Output one JSON object. Data only: no code, no URLs, no file names. Units are pixels, seconds, degrees. Origin is top left. y grows downwards.
Canvas by `format`: "vertical" 1080x1920, "landscape" 1920x1080, "square" 1080x1080. 30 frames per second.

{"title": str, "format": ..., "palette": {"name": "#RRGGBB", ...4-14 colours}, "symbols": {"id": {"layers": [Layer...]}}, "scenes": [Scene...]}

- **Color**: a palette name, "name/0.4" (with opacity) or "#RRGGBB".
- **Paint**: a Color, or {"type":"linear","from":[x,y],"to":[x,y],"stops":[[0,Color],[1,Color]]}, or {"type":"radial","at":[x,y],"r":n,"stops":[...]}. Gradient coordinates are in the shape's own space.
- **Animated value**: a number, or key frames [[t, value, ease?], ...] with t in seconds from the start of the scene. `ease` is how the value arrives at this key: linear, in, out, in_out (default), back (overshoots), bounce, hold.
- **Symbol**: a reusable drawing around the origin (0,0) (a character, a cup, a bean). Every scene that shows the same thing uses the same symbol, so it stays identical. Animations inside a symbol use the scene's time.
- **Scene**: {"background": Paint, "camera": {"zoom": AV, "x": AV, "y": AV}, "transition": {"kind": "cut|fade|slide_up|slide_left|circle|wipe", "seconds": 0.3-1.2}, "layers": [Layer...]} (drawn in order, first is furthest back; the transition is how this scene enters, while the scene before runs on underneath)
- **Layer**: {"x","y","scale","scale_x","scale_y","rotate","opacity": numbers, "pivot": [x,y] (centre of scale/rotate in the layer's space), "anim": {"x": AV, "rotate": AV, ...same names, replaces the static value}, "wiggle": {"rotate": [amount, cycles_per_second, phase]}, "blend": "normal|multiply|screen|overlay|add|soft_light", "blur": n, "shadow": {"dx","dy","blur","color"}, "clip": Shape (rect, ellipse, path or wave), "shapes": [Shape...], "layers": [child Layer...]} (shapes first, then children; at most 5 levels)
- **Shape** (all take "fill": Paint, "stroke": {"paint": Paint, "width": n, "dash": [on,off]}, "opacity": AV; geometry shapes also take "blur": n and "draw": AV 0-1, which draws only that part of the outline and needs a stroke):
  - {"type":"rect","x","y","w","h","r"} ; {"type":"ellipse","x","y","rx","ry"} (x,y is the centre)
  - {"type":"path","d": SVG path data} or {"type":"path","morph": [[t, d, ease?], ...]} (every d with exactly the same commands)
  - {"type":"wave","x","y","w","h","level": AV (y of the liquid's surface), "amount": AV} fills from the surface down to y+h: liquid in a clipped container
  - {"type":"text","text","x","y" (baseline of the first line),"size","font": "grotesk|grotesk-medium|sans|sans-bold|serif|serif-black|hand","align":"left|center|right","max_width","line_height","reveal":"none|words|rise|letters|type|fade|pop","at": seconds}
  - {"type":"symbol","id","x","y","scale": AV,"rotate": AV,"flip": bool}
  - {"type":"particles","count" 1-120,"area":[x,y,w,h],"motion":"drift|fall|rise|burst","size":[min,max],"speed","seed","at","spin","blur", "fill": Paint or "symbol": id (symbol drawn at size/100)}

Craft: keep text inside a safe area (vertical: x 90-990, y 160-1640), at least 44 px high, on calm background, at most ~7 words at a time, never over a busy or same-toned area. Build depth: background, mid, subject, foreground; soft shadows, highlights and gradients on every subject; no flat grey boxes. Something always moves, but one main action per scene. Build subjects from many small shapes (15-60), with an outline-free, layered look. Give each scene its own composition (close-up, wide, top view), not the same layout again.

## Additions of version 1 (not in the experiment)

Both trials printed repeated items with a helper script. The app never runs such a script, so the format covers it:

- **Shape `repeat`**: `{"type":"repeat","of": Shape,"count": 2-200,"layout": ...,"x","y","seed": n,"jitter": {"x","y",
  "rotate" 0-180,"scale" 0-1}}`. `of` is a rect, ellipse, path, wave or symbol. The copies are placed from (x, y):
  `row` needs `"step": [dx, dy]`; `grid` needs `"step"` and `"columns"`; `ring` needs `"radius"` and takes `"turn": true` to
  point every copy outwards; `scatter` needs `"area": [x, y, w, h]` (relative to x, y) and fills it with a seeded generator,
  so the result never changes between renders. Use `clip` on the layer to scatter inside a shape. Copies count towards the
  5,000 shapes one picture may draw.
- **Layer `name` and `hidden`**; **symbol `variants`**: `{"awake": {"show": [names], "hide": [names]}}` shows or hides layers
  of the symbol by name. A use of the symbol takes `"variant"`, `"tint": {palette name: Color}` (replaces that palette
  colour inside the symbol) and `"start": seconds` (its animations begin that much later).
- **Motion along a path**: `"follow": {"d": path, "at": AV 0-1, "turn": bool}` on a layer.
- **Attach**: `"attach": "name"` draws a layer (a stream, steam) in the moving space of a named layer beside it. The named
  layer may not be attached itself.

The length and the id of a scene are not part of the scene data: the plan sets them. `title` is not either. Symbols nest at
most 3 levels. Texts use only characters that all bundled fonts have (`glyphs.py`): no emoji and nothing invisible.

## Rendering rules the experiment proved necessary

- Blur and shadow are drawn at 1/2 to 1/8 size, only over the area they touch, then scaled up. Full-size effects made a frame
  10 times slower.
- A layer's shadow is drawn from a flat copy of the layer, without the effects inside it.
- Everything random is seeded, and time comes only from the frame number: same input, same picture.
- Frames are independent, so a video can be drawn in parts at the same time and joined without re-encoding.
