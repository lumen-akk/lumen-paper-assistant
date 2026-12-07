"""Inspect native raster detail in a PDF crop without rendering or editing it.

``inspect_pdf_crop(pdf, page_number, clip=None)`` uses display-page, top-left
PDF points. Ordinary axis-aligned image placements, rectangular clipping and
Form XObjects are supported. Unsupported relevant content makes source_kind
``unknown``; retained regions are observations, not a completeness guarantee.
No rendering DPI participates in any native-pixel calculation.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path


MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_STREAM_BYTES = 16 * 1024 * 1024
MAX_TOTAL_STREAM_BYTES = 64 * 1024 * 1024
MAX_OPERATIONS = 200000
MAX_OBJECTS = 2048
MAX_DEPTH = 24
MAX_REGIONS = 2048
EPS = 1e-7
IDENTITY = (1., 0., 0., 1., 0., 0.)


def _resolved(value):
    return value.get_object() if hasattr(value, "get_object") else value


def _pdf_bool(value):
    # pypdf BooleanObject(False) itself is truthy; its .value is the PDF value.
    return bool(value.value if hasattr(value, "value") else value)


def _numbers(values, count=None):
    result = tuple(float(x) for x in values)
    if (count is not None and len(result) != count) or not all(math.isfinite(x) for x in result):
        raise ValueError("Expected finite numeric operands of the required length")
    return result


def _matrix(parent, local):
    """Composition parent(local(point)), using PDF [a b c d e f]."""
    a, b, c, d, e, f = parent
    g, h, i, j, k, l = local
    return _numbers((a*g+c*h, b*g+d*h, a*i+c*j, b*i+d*j, a*k+c*l+e, b*k+d*l+f), 6)


def _point(matrix, x, y):
    a, b, c, d, e, f = matrix
    return _numbers((a*x+c*y+e, b*x+d*y+f), 2)


def _axis_aligned(matrix):
    return abs(matrix[1]) < EPS and abs(matrix[2]) < EPS and abs(matrix[0]) > EPS and abs(matrix[3]) > EPS


def _bounds(points):
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _transform_box(matrix, box):
    x0, y0, x1, y1 = box
    return _bounds([_point(matrix, x, y) for x, y in ((x0,y0), (x1,y0), (x1,y1), (x0,y1))])


def _intersection(a, b):
    if a is None or b is None:
        return None
    result = (max(a[0],b[0]), max(a[1],b[1]), min(a[2],b[2]), min(a[3],b[3]))
    return result if result[2] > result[0] + EPS and result[3] > result[1] + EPS else None


def _rounded(values):
    return [round(v, 6) if round(v, 6) != 0 or v == 0 else v for v in _numbers(values)]


def _complex_group(group):
    if group is None:
        return False
    group = _resolved(group)
    # Ordinary RGB/CMYK transparency groups do not alter raster sample density.
    # Masks, opacity and blend modes on actual painting are checked separately.
    return group.get("/S") != "/Transparency" or _pdf_bool(group.get("/K", False))


class _Inspection:
    def __init__(self, reader, result, clip):
        self.reader, self.result, self.clip = reader, result, clip
        self.operations = self.objects = self.decoded_bytes = 0
        self.vector_regions = []
        self.issue_keys = set()

    def issue(self, code, message):
        if (code, message) not in self.issue_keys:
            self.issue_keys.add((code, message))
            self.result["issues"].append({"code": code, "message": message})

    def visible(self, state, bounds):
        return _intersection(_intersection(bounds, state["clip"]), self.clip)

    def complex_state(self, state):
        if state.get("complex"):
            self.issue("COMPLEX_GRAPHICS_STATE", "Relevant content uses transparency, a mask, pattern, or unsupported graphics state.")

    def vector(self, state, bounds, kind):
        intersection = self.visible(state, bounds)
        if intersection is None:
            return
        self.complex_state(state)
        if len(self.vector_regions) >= MAX_REGIONS:
            raise ValueError("Vector-region limit exceeded")
        self.vector_regions.append({"box": _rounded(intersection), "kind": kind})

    def image(self, image, state, name):
        bounds = _transform_box(state["matrix"], (0.,0.,1.,1.))
        overlap = self.visible(state, bounds)
        if overlap is None:
            return
        self.complex_state(state)
        if not _axis_aligned(state["matrix"]):
            self.issue("COMPLEX_IMAGE_TRANSFORM", f"Image {name} has rotation/shear or a degenerate transform; sampling axes are unresolved.")
            return
        width, height = _numbers((image.get("/Width", 0), image.get("/Height", 0)), 2)
        if (width <= 0 or height <= 0 or width != int(width) or height != int(height)
                or width > 2**31-1 or height > 2**31-1):
            self.issue("INVALID_IMAGE_DIMENSIONS", f"Image {name} has invalid native pixel dimensions.")
            return
        if image.get("/SMask") is not None or image.get("/Mask") is not None or image.get("/SMaskInData", 0):
            self.issue("MASKED_IMAGE", f"Image {name} has a mask; its actual visible pixel region is not fully resolved.")
        if image.get("/Alternates") is not None:
            self.issue("ALTERNATE_IMAGE", f"Image {name} has alternate representations whose selection is unresolved.")
        if image.get("/OC") is not None:
            self.issue("OPTIONAL_CONTENT", f"Image {name} visibility depends on optional content.")
        crop_width, crop_height = self.clip[2]-self.clip[0], self.clip[3]-self.clip[1]
        density_x, density_y = width/(bounds[2]-bounds[0]), height/(bounds[3]-bounds[1])
        ow, oh = overlap[2]-overlap[0], overlap[3]-overlap[1]
        if len(self.result["regions"]) >= MAX_REGIONS:
            raise ValueError("Image-region limit exceeded")
        self.result["regions"].append({
            "name": str(name), "box": _rounded(overlap), "image_box": _rounded(bounds),
            "box_fraction": _rounded(((overlap[0]-self.clip[0])/crop_width,
                                      (overlap[1]-self.clip[1])/crop_height,
                                      ow/crop_width, oh/crop_height)),
            "native_pixels": _rounded((ow*density_x, oh*density_y)),
            "effective_crop_pixels": _rounded((crop_width*density_x, crop_height*density_y)),
            "embedded_pixels": [int(width), int(height)],
            "native_ppi": _rounded((72*density_x, 72*density_y)),
            "filters": [str(v) for v in _resolved(image.get("/Filter", []))] if isinstance(_resolved(image.get("/Filter", [])), list)
                       else [str(image["/Filter"])] if image.get("/Filter") is not None else [],
            "interpolate_hint": _pdf_bool(image.get("/Interpolate", False)),
        })

    def content_operations(self, value):
        from pypdf.generic import ContentStream, DecodedStreamObject
        value = _resolved(value)
        streams = list(value) if isinstance(value, list) else [value]
        if len(streams) > MAX_OBJECTS:
            raise ValueError("Content-stream count limit exceeded")
        chunks = []
        for stream in streams:
            stream = _resolved(stream)
            if stream is None:
                continue
            data = stream.get_data()
            self.decoded_bytes += len(data)
            if len(data) > MAX_STREAM_BYTES or self.decoded_bytes > MAX_TOTAL_STREAM_BYTES:
                raise ValueError("Decoded content-stream size limit exceeded")
            chunks.append(data)
        decoded = DecodedStreamObject()
        decoded.set_data(b"\n".join(chunks))
        operations = ContentStream(decoded, self.reader).operations
        self.operations += len(operations)
        if self.operations > MAX_OPERATIONS:
            raise ValueError("Content-operation limit exceeded")
        return operations

    def text(self, value, state, resources):
        """Conservative text extent is used only to classify vector involvement."""
        if not isinstance(value, (str, bytes)) or not value:
            return
        font = _resolved(_resolved(resources.get("/Font", {})).get(state["font"], {}))
        descriptor = _resolved(font.get("/FontDescriptor", {}))
        # Standard-font fallback is intentionally wide; glyph-specific layout is
        # outside this inspector. Raster region sampling never depends on it.
        bbox = _numbers(descriptor.get("/FontBBox", (-500, -500, 2000, 1500)), 4)
        widths = _resolved(font.get("/Widths", []))
        if len(widths) > 65536:
            raise ValueError("Font-width table limit exceeded")
        max_advance = max([1000., bbox[2], float(descriptor.get("/MaxWidth", 0))] + [float(w) for w in widths])
        try:
            raw = value.original_bytes if hasattr(value, "original_bytes") else value
        except Exception:
            raw = value
        count = len(raw)
        fs = state["font_size"]
        spaces = raw.count(b" ") if isinstance(raw,bytes) else raw.count(" ")
        spacing = count * state["char_space"] + spaces * state["word_space"]
        advance_min,advance_max = spacing, count * max_advance * fs / 1000 + spacing
        first_char = font.get("/FirstChar")
        if isinstance(raw,bytes) and first_char is not None and widths and all(0 <= code-int(first_char) < len(widths) for code in raw):
            advance_min = advance_max = sum(float(widths[code-int(first_char)]) for code in raw)*fs/1000 + spacing
        bounds = (state["text_advance_min"] + min(0., bbox[0]*fs/1000), bbox[1]*fs/1000 + state["rise"],
                  state["text_advance_max"] + max(advance_max,0.) + max(0., bbox[2]*fs/1000), bbox[3]*fs/1000 + state["rise"])
        transform = _matrix(state["matrix"], _matrix(state["tm"], (state["hscale"],0.,0.,1.,0.,0.)))
        visible = self.visible(state, _transform_box(transform, bounds))
        if visible is not None and state["render_mode"] != 3:
            if font.get("/Subtype") == "/Type3" or not font:
                self.issue("UNRESOLVED_FONT_CONTENT", "Relevant text uses a Type3 or missing font; glyphs may contain raster content.")
            if state["render_mode"] >= 4:
                self.issue("TEXT_CLIPPING", "Relevant text contributes to a clipping path; visible image regions are unresolved.")
            self.vector(state, _transform_box(transform, bounds), "text_conservative_bounds")
        # Keep an interval when font advance is unresolved; a guessed single
        # advance could skip relevant later glyphs on the same line.
        state["text_advance_min"] += min(advance_min,advance_max)
        state["text_advance_max"] += max(advance_min,advance_max)

    def walk(self, content, resources, initial, depth=0, ancestry=()):
        if depth > MAX_DEPTH:
            raise ValueError("Form nesting limit exceeded")
        resources = _resolved(resources) or {}
        state = dict(initial)
        stack, path_points = [], []
        rect_only, rectangle_count, clip_pending = True, 0, False
        paint_ops = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
        harmless = {b"BT", b"ET", b"J", b"j", b"d", b"ri", b"i", b"g", b"G", b"rg", b"RG", b"k", b"K",
                    b"BMC", b"EMC", b"MP", b"DP", b"BX", b"EX"}
        for operands, op in self.content_operations(content):
            if op == b"q":
                if len(stack) >= 128:
                    raise ValueError("Graphics-state stack limit exceeded")
                stack.append(dict(state))
            elif op == b"Q":
                if not stack:
                    raise ValueError("Unbalanced graphics-state restore")
                state = stack.pop()
            elif op == b"cm":
                state["matrix"] = _matrix(state["matrix"], _numbers(operands, 6))
            elif op == b"Do":
                self.objects += 1
                if self.objects > MAX_OBJECTS:
                    raise ValueError("XObject invocation limit exceeded")
                reference = _resolved(resources.get("/XObject", {})).get(operands[0])
                if reference is None:
                    self.issue("MISSING_XOBJECT", f"Missing XObject {operands[0]}.")
                    continue
                obj = _resolved(reference)
                subtype = obj.get("/Subtype")
                if subtype == "/Image":
                    self.image(obj, state, operands[0])
                elif subtype == "/Form":
                    key = (getattr(reference, "idnum", None), getattr(reference, "generation", None), id(obj))
                    if key in ancestry:
                        raise ValueError("Cyclic Form XObject reference")
                    form_state = dict(state)
                    form_state["matrix"] = _matrix(state["matrix"], _numbers(obj.get("/Matrix", IDENTITY), 6))
                    bbox = _numbers(obj.get("/BBox", ()), 4)
                    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                        raise ValueError("Invalid Form bounding box")
                    bounds = _transform_box(form_state["matrix"], bbox)
                    if self.visible(state, bounds) is None:
                        continue
                    if not _axis_aligned(form_state["matrix"]):
                        self.issue("COMPLEX_FORM_TRANSFORM", "A relevant Form has rotation/shear; rectangular clipping cannot be guaranteed.")
                    if _complex_group(obj.get("/Group")) or obj.get("/OC") is not None:
                        form_state["complex"] = True
                    form_state["clip"] = _intersection(state["clip"], bounds)
                    self.walk(obj, obj.get("/Resources", resources), form_state, depth+1, ancestry+(key,))
                else:
                    self.issue("UNSUPPORTED_XOBJECT", f"Unsupported XObject type {subtype}.")
            elif op in {b"m", b"l", b"c", b"v", b"y"}:
                numbers = _numbers(operands)
                if len(numbers) % 2:
                    raise ValueError("Invalid path operands")
                path_points.extend(_point(state["matrix"], numbers[i], numbers[i+1]) for i in range(0,len(numbers),2))
                rect_only = False
            elif op == b"re":
                x, y, w, h = _numbers(operands, 4)
                path_points.extend(_point(state["matrix"], px, py) for px,py in ((x,y),(x+w,y),(x+w,y+h),(x,y+h)))
                rectangle_count += 1
                rect_only = rect_only and _axis_aligned(state["matrix"])
            elif op == b"h":
                pass
            elif op in {b"W", b"W*"}:
                clip_pending = True
            elif op in paint_ops or op == b"n":
                bounds = _bounds(path_points) if path_points else None
                if bounds is not None and op in paint_ops:
                    if op in {b"S", b"s", b"B", b"B*", b"b", b"b*"}:
                        expansion = max(abs(v) for v in state["matrix"][:4]) * max(state["line_width"], 0.01) * state["miter"] / 2
                        bounds = (bounds[0]-expansion,bounds[1]-expansion,bounds[2]+expansion,bounds[3]+expansion)
                    self.vector(state, bounds, "path")
                if clip_pending:
                    clip_bounds = _bounds(path_points) if path_points else None
                    if (not rect_only or rectangle_count != 1) and self.visible(state, clip_bounds) is not None:
                        self.issue("COMPLEX_CLIP_PATH", "A relevant clipping path is not a single axis-aligned rectangle.")
                    state["clip"] = _intersection(state["clip"], clip_bounds)
                path_points, rect_only, rectangle_count, clip_pending = [], True, 0, False
            elif op == b"w":
                state["line_width"] = _numbers(operands,1)[0]
            elif op == b"M":
                state["miter"] = _numbers(operands,1)[0]
            elif op == b"gs":
                from pypdf.generic import NameObject
                ext = _resolved(_resolved(resources.get("/ExtGState", {})).get(operands[0], {}))
                if not ext:
                    state["complex"] = True
                for key,value in ext.items():
                    if key == "/LW": state["line_width"] = float(value)
                    elif key == "/ML": state["miter"] = float(value)
                    elif key in {"/Type", "/LC", "/LJ", "/D", "/RI", "/FL", "/SA", "/OP", "/op", "/OPM"}: pass
                    elif key in {"/ca", "/CA"} and float(value) == 1: pass
                    elif key == "/BM" and str(value) == "/Normal": pass
                    elif key == "/SMask" and str(value) == "/None": pass
                    # Default black generation/undercolor removal and bounded
                    # shading smoothness affect color rendering, not geometry,
                    # opacity, masks, or the number of native raster samples.
                    # Custom functions and malformed values remain unresolved.
                    elif (key in {"/BG2", "/UCR2"} and isinstance(_resolved(value), NameObject)
                          and str(_resolved(value)) == "/Default"): pass
                    elif (key == "/SM" and isinstance(value, (int, float))
                          and not isinstance(value, bool) and 0 <= _numbers((value,), 1)[0] <= 1): pass
                    else: state["complex"] = True
            elif op == b"Tf":
                state["font"], state["font_size"] = operands[0], abs(_numbers(operands[1:],1)[0])
            elif op == b"Tm":
                state["tm"] = state["tlm"] = _numbers(operands,6)
                state["text_advance_min"] = state["text_advance_max"] = 0.
            elif op in {b"Td", b"TD"}:
                tx,ty = _numbers(operands,2)
                if op == b"TD": state["leading"] = -ty
                state["tm"] = state["tlm"] = _matrix(state["tlm"], (1.,0.,0.,1.,tx,ty))
                state["text_advance_min"] = state["text_advance_max"] = 0.
            elif op == b"T*":
                state["tm"] = state["tlm"] = _matrix(state["tlm"], (1.,0.,0.,1.,0.,-state["leading"]))
                state["text_advance_min"] = state["text_advance_max"] = 0.
            elif op in {b"TL", b"Tc", b"Tw", b"Tz", b"Ts", b"Tr"}:
                key = {b"TL":"leading", b"Tc":"char_space", b"Tw":"word_space", b"Tz":"hscale", b"Ts":"rise", b"Tr":"render_mode"}[op]
                state[key] = _numbers(operands,1)[0] / (100 if op == b"Tz" else 1)
            elif op in {b"Tj", b"'", b'"'}:
                if op != b"Tj":
                    if op == b'"': state["word_space"],state["char_space"] = _numbers(operands[:2],2)
                    state["tm"] = state["tlm"] = _matrix(state["tlm"], (1.,0.,0.,1.,0.,-state["leading"]))
                    state["text_advance_min"] = state["text_advance_max"] = 0.
                self.text(operands[-1], state, resources)
            elif op == b"TJ":
                for value in operands[0]:
                    if isinstance(value, (int,float)):
                        state["tm"] = _matrix(state["tm"], (1.,0.,0.,1.,-float(value)*state["font_size"]*state["hscale"]/1000,0.))
                    else: self.text(value,state,resources)
            elif op == b"BDC":
                if str(operands[0]) == "/OC":
                    self.issue("OPTIONAL_CONTENT", "Page content includes optional-content visibility.")
            elif op in {b"CS", b"cs", b"SCN", b"scn"}:
                # Named patterns can contain images; do not call them vectors.
                if op in {b"SCN", b"scn"} and any(isinstance(v,str) and v.startswith("/") for v in operands):
                    state["complex"] = True
                elif op in {b"CS", b"cs"} and str(operands[0]) == "/Pattern":
                    state["complex"] = True
            elif op in {b"SC", b"sc"}:
                pass
            elif op in harmless:
                if op == b"BT":
                    state["tm"] = state["tlm"] = IDENTITY
                    state["text_advance_min"] = state["text_advance_max"] = 0.
            else:
                self.issue("UNSUPPORTED_CONTENT_OPERATOR", f"Unsupported operator {op!r}; raster completeness cannot be guaranteed.")
        if stack:
            raise ValueError("Unbalanced graphics-state save")


def inspect_pdf_crop(pdf, page_number, clip=None):
    """Return a JSON-serializable native-detail report, without rendering.

    Invalid inputs/dependencies/content produce ``unknown`` plus issues. In an
    unknown report, any collected regions are partial evidence, never a pass.
    ``clip`` may be null only when page geometry itself could not be inspected.
    """
    source = Path(pdf).expanduser().resolve()
    result = {"schema_version": 1, "source_kind": "unknown", "source_pdf": str(source),
              "source_sha256": None, "page": page_number, "clip": None,
              "regions": [], "issues": [], "analysis_complete": False,
              "method": "PDF content geometry and embedded image dimensions; no rendering",
              "limits": ["Native pixel counts do not establish focus, compression quality, label readability, or scientific accuracy.",
                         "Vector/text involvement uses conservative bounds; overlapping objects are not visually composited.",
                         "Unknown results and their partial regions require source inspection."]}
    try:
        if clip is not None:
            result["clip"] = list(_numbers(clip,4))
            if result["clip"][0] >= result["clip"][2] or result["clip"][1] >= result["clip"][3]:
                raise ValueError("Crop must have positive width and height")
        if type(page_number) is not int or page_number < 1:
            raise ValueError("page_number must be an integer starting at 1")
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("PDF file-size limit exceeded")
        digest = hashlib.sha256()
        with source.open("rb") as handle:
            for block in iter(lambda: handle.read(1024*1024), b""):
                digest.update(block)
        result["source_sha256"] = digest.hexdigest()
        try:
            from pypdf import PdfReader
        except ImportError:
            result["issues"].append({"code":"MISSING_DEPENDENCY", "message":"pypdf is unavailable; no dependency was installed."})
            return result
        reader = PdfReader(source)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDFs are not inspected")
        if page_number > len(reader.pages):
            raise ValueError("page_number is beyond the PDF page count")
        page = reader.pages[page_number-1]
        media, cropbox = _numbers(page.mediabox,4), _numbers(page.cropbox,4)
        rotation = int(page.rotation or 0) % 360
        display_width,display_height = cropbox[2]-cropbox[0],cropbox[3]-cropbox[1]
        if rotation in {90,270}: display_width,display_height = display_height,display_width
        if display_width <= 0 or display_height <= 0:
            raise ValueError("Invalid PDF page dimensions")
        if result["clip"] is None: result["clip"] = [0.,0.,display_width,display_height]
        clip = tuple(result["clip"])
        if clip[0] < 0 or clip[1] < 0 or clip[2] > display_width+EPS or clip[3] > display_height+EPS:
            raise ValueError("Crop is outside the displayed page")
        result["page_size_points"] = [display_width,display_height]
        if rotation:
            result["issues"].append({"code":"PAGE_ROTATION", "message":"Rotated page coordinates are not resolved by this inspector."})
        if any(abs(a-b)>EPS for a,b in zip(media,cropbox)):
            result["issues"].append({"code":"NONDEFAULT_CROPBOX", "message":"CropBox differs from MediaBox; display-coordinate mapping requires manual verification."})
        if float(page.get("/UserUnit",1)) != 1:
            result["issues"].append({"code":"NONDEFAULT_USERUNIT", "message":"Nondefault PDF UserUnit is unsupported."})
        if result["issues"]: return result
        inspection = _Inspection(reader,result,clip)
        base = (1.,0.,0.,-1.,-media[0],media[3])
        state = {"matrix":base, "clip":(0.,0.,display_width,display_height), "complex":_complex_group(page.get("/Group")),
                 "font":None, "font_size":12., "tm":IDENTITY, "tlm":IDENTITY, "leading":0.,
                 "char_space":0., "word_space":0., "hscale":1., "rise":0., "render_mode":0,
                 "text_advance_min":0., "text_advance_max":0., "line_width":1., "miter":10.}
        annotations = _resolved(page.get("/Annots",[]))
        if len(annotations) > MAX_OBJECTS:
            raise ValueError("Annotation count limit exceeded")
        for annotation in annotations:
            obj = _resolved(annotation)
            rect = _numbers(obj.get("/Rect",()),4)
            if _intersection(_transform_box(base,rect),clip) is not None:
                inspection.issue("ANNOTATION_APPEARANCE", "An annotation overlaps the crop; its appearance is not inspected.")
        inspection.walk(page.get("/Contents"), page.get("/Resources",{}), state)
        result["vector_regions"] = inspection.vector_regions
        result["operations_inspected"] = inspection.operations
        result["xobject_invocations"] = inspection.objects
        if not result["issues"]:
            raster, vector = bool(result["regions"]), bool(inspection.vector_regions)
            if raster or vector:
                result["source_kind"] = "mixed" if raster and vector else "raster" if raster else "vector"
                result["analysis_complete"] = True
            else:
                inspection.issue("NO_RESOLVED_CONTENT", "No painted content was resolved in this crop; a blank crop is not a quality pass.")
    except Exception as exc:
        result["source_kind"] = "unknown"
        result["analysis_complete"] = False
        result["issues"].append({"code":"ANALYSIS_FAILED", "message":str(exc)})
    return result
