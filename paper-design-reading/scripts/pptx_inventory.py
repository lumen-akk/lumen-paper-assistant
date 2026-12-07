"""Read-only, dependency-free inventory of pictures actually referenced by PPTX slides.

``inventory(Path(...))`` follows presentation relationships and the stored slide-ID
list, rather than sorting slide filenames. It does not extract files or fetch links.
Picture hashes describe exact embedded bytes, not visual similarity or provenance.

Supported: Transitional PresentationML, ordinary shapes/groups/pictures/tables,
bounded classic charts (cached values and optional embedded XLSX), native diagram
content/connection signatures,
picture fills/bullets, SVG plus its raster fallback, inherited non-placeholder
layout/master shapes, and inherited backgrounds (including theme fill references).
This is an OOXML inventory, not a renderer: overlap, full transparency, animation
state, and images inside unsupported graphic objects require visual inspection.
Unsupported constructs and malformed references are reported in ``issues``; callers
must not interpret a nonempty inventory as a successful completeness check.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import posixpath
import re
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
# graphicData's table type URI is distinct from the DrawingML element namespace.
TABLE_URI = "http://schemas.openxmlformats.org/drawingml/2006/table"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
SVG = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
CREATION_ID_NS = "http://schemas.microsoft.com/office/drawing/2014/main"
CREATION_ID_EXT = "{FF2B5EF4-FFF2-40B4-BE49-F238E27FC236}"
GUID = re.compile(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}\Z")
NS = {"p": P, "a": A, "r": R, "svg": SVG, "mc": MC, "c": C}
SHAPES = {"sp", "pic", "graphicFrame", "cxnSp", "grpSp", "contentPart"}
FILL_TAGS = {f"{{{A}}}{x}" for x in (
    "noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill")}
MAX_XML_BYTES = 32 * 1024 * 1024
MAX_MEDIA_BYTES = 256 * 1024 * 1024
MAX_PARTS = 100000


def _tag(namespace: str, local: str) -> str:
    return f"{{{namespace}}}{local}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.lower() not in {"false", "0", "off"}


def _canonical(node: ET.Element | None):
    """Prefix/attribute-order independent geometry data for placement signatures."""
    if node is None:
        return None
    return [node.tag, sorted(node.attrib.items()), (node.text or "").strip(),
            [_canonical(child) for child in node]]


def _canonical_native_shape(node: ET.Element, parent: ET.Element | None = None):
    """Keep scientific content; ignore only a standard Office creation GUID.

    This changes native shape content signatures only. Extension containers,
    object IDs, relationships, other attributes/elements and malformed metadata
    remain signed. Existing hashes containing this metadata require re-review;
    no old manifest is migrated or accepted by a legacy-hash fallback.
    """
    attributes = node.attrib
    if (node.tag == _tag(CREATION_ID_NS, "creationId")
            and parent is not None and parent.tag == _tag(A, "ext")
            and parent.get("uri") == CREATION_ID_EXT
            and set(attributes) == {"id"} and GUID.fullmatch(attributes["id"])
            and not len(node) and not (node.text or "").strip()):
        attributes = {}  # The only omitted datum is this export-time GUID.
    return [node.tag, sorted(attributes.items()), (node.text or "").strip(),
            [_canonical_native_shape(child, node) for child in node]]


def _sha_json(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def _shape_nv(shape: ET.Element) -> ET.Element | None:
    for child in shape:
        if _local(child.tag).startswith("nv"):
            found = child.find("p:cNvPr", NS)
            if found is not None:
                return found
    return None


def _placeholder(shape: ET.Element) -> bool:
    return any(child.find("p:nvPr/p:ph", NS) is not None
               for child in shape if _local(child.tag).startswith("nv"))


def _transform(shape: ET.Element) -> ET.Element | None:
    for path in ("p:spPr/a:xfrm", "p:grpSpPr/a:xfrm", "p:xfrm"):
        value = shape.find(path, NS)
        if value is not None:
            return value
    return None


def _text_body(body: ET.Element) -> str:
    paragraphs = []
    for paragraph in body.findall("a:p", NS):
        parts = []
        for node in paragraph.iter():
            if node.tag == _tag(A, "t"):
                parts.append(node.text or "")
            elif node.tag == _tag(A, "br"):
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


class _Reader:
    def __init__(self, archive: zipfile.ZipFile, result: dict):
        self.archive = archive
        self.result = result
        self.parts: dict[str, zipfile.ZipInfo] = {}
        self.xml_cache: dict[str, ET.Element | None] = {}
        self.rel_cache: dict[str, dict] = {}
        self.hash_cache: dict[str, str | None] = {}
        self.issue_keys = set()
        infos = archive.infolist()
        if len(infos) > MAX_PARTS:
            self.issue("PACKAGE_TOO_LARGE", "error", "PPTX contains too many ZIP entries.")
            return
        for info in infos:
            name = info.filename
            if info.is_dir():
                continue
            if (not name or name.startswith("/") or "\\" in name or "\x00" in name
                    or any(p in {"", ".", ".."} for p in name.split("/"))):
                self.issue("UNSAFE_PACKAGE_PATH", "error", "Noncanonical ZIP part path.", part=name)
                continue
            if name in self.parts:
                self.issue("DUPLICATE_PACKAGE_PART", "error", "Duplicate ZIP part name.", part=name)
            else:
                self.parts[name] = info

    def issue(self, code: str, severity: str, message: str, **context):
        item = {"code": code, "severity": severity, "message": message, **context}
        key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if key not in self.issue_keys:
            self.result["issues"].append(item)
            self.issue_keys.add(key)

    def read(self, part: str, limit: int) -> bytes | None:
        info = self.parts.get(part)
        if info is None:
            self.issue("MISSING_PART", "error", "Referenced package part is missing.", part=part)
            return None
        if info.file_size > limit:
            self.issue("PART_TOO_LARGE", "error", "Part exceeds inventory size limit.", part=part)
            return None
        try:
            return self.archive.read(info)
        except (OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
            self.issue("UNREADABLE_PART", "error", str(exc), part=part)
            return None

    def xml(self, part: str) -> ET.Element | None:
        if part in self.xml_cache:
            return self.xml_cache[part]
        root = None
        data = self.read(part, MAX_XML_BYTES)
        if data is not None:
            # ElementTree never fetches external entities. Reject DTDs as well, including
            # UTF-16/32 encodings, so entity expansion cannot occur during parsing.
            probe = data.replace(b"\x00", b"").upper()
            if b"<!DOCTYPE" in probe or b"<!ENTITY" in probe:
                self.issue("UNSAFE_XML", "error", "DTD/entity declarations are unsupported.", part=part)
            else:
                try:
                    root = ET.fromstring(data)
                except ET.ParseError as exc:
                    self.issue("INVALID_XML", "error", str(exc), part=part)
                if root is not None and any(
                    "purl.oclc.org/ooxml" in token
                    for node in root.iter() for token in [node.tag, *node.attrib]
                ):
                    self.issue("UNSUPPORTED_STRICT_OOXML", "error",
                               "Strict OOXML namespaces are not supported; no completeness claim can be made.", part=part)
                    root = None
        self.xml_cache[part] = root
        return root

    def rels(self, owner: str) -> dict:
        if owner in self.rel_cache:
            return self.rel_cache[owner]
        rel_part = (posixpath.join(posixpath.dirname(owner), "_rels",
                                  posixpath.basename(owner) + ".rels")
                    if owner else "_rels/.rels")
        rows = {}
        if rel_part in self.parts:
            root = self.xml(rel_part)
            if root is not None:
                if root.tag != _tag(PKG, "Relationships"):
                    self.issue("UNSUPPORTED_RELATIONSHIP_NAMESPACE", "error",
                               "Unrecognized relationship document namespace.", part=rel_part)
                else:
                    for relation in root:
                        if relation.tag != _tag(PKG, "Relationship"):
                            self.issue("INVALID_RELATIONSHIPS", "error",
                                       "Unrecognized relationship entry.", part=rel_part)
                            continue
                        rid = relation.get("Id", "")
                        if not rid or rid in rows:
                            self.issue("DUPLICATE_OR_MISSING_RELATIONSHIP_ID", "error",
                                       "Relationships must have unique nonempty IDs.", part=rel_part, relationship_id=rid)
                            continue
                        rows[rid] = dict(relation.attrib)
        self.rel_cache[owner] = rows
        return rows

    def resolve(self, owner: str, rid: str, expected: str | None = None) -> str | None:
        row = self.rels(owner).get(rid)
        if row is None:
            self.issue("MISSING_RELATIONSHIP", "error", "Referenced relationship ID is missing.",
                       part=owner, relationship_id=rid)
            return None
        if row.get("TargetMode", "Internal").lower() != "internal":
            self.issue("EXTERNAL_RELATIONSHIP", "error", "External references are not fetched or attributed.",
                       part=owner, relationship_id=rid, relationship_type=row.get("Type", ""))
            return None
        rel_type = row.get("Type", "")
        if "purl.oclc.org/ooxml" in rel_type:
            self.issue("UNSUPPORTED_STRICT_OOXML", "error", "Strict relationship types are unsupported.", part=owner)
            return None
        if expected and rel_type != f"{R}/{expected}":
            self.issue("UNEXPECTED_RELATIONSHIP_TYPE", "error", "Relationship has an unexpected type.",
                       part=owner, relationship_id=rid, expected=expected, actual=rel_type)
            return None
        target = row.get("Target", "")
        try:
            parsed = urlsplit(target)
            decoded = unquote(parsed.path, errors="strict")
        except (ValueError, UnicodeError):
            decoded = ""
            parsed = None
        if (not decoded or parsed is None or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment
                or "\\" in decoded or "\x00" in decoded or ":" in decoded):
            self.issue("UNSAFE_RELATIONSHIP_TARGET", "error", "Relationship target is not a safe package path.",
                       part=owner, relationship_id=rid)
            return None
        stack = [] if decoded.startswith("/") else posixpath.dirname(owner).split("/")
        stack = [p for p in stack if p]
        for component in decoded.split("/"):
            if component in {"", "."}:
                continue
            if component == "..":
                if not stack:
                    self.issue("UNSAFE_RELATIONSHIP_TARGET", "error", "Relationship escapes the package root.",
                               part=owner, relationship_id=rid)
                    return None
                stack.pop()
            else:
                stack.append(component)
        part = "/".join(stack)
        if part not in self.parts:
            self.issue("MISSING_PART", "error", "Relationship target is missing from the package.",
                       part=part, owner_part=owner, relationship_id=rid)
            return None
        return part

    def related(self, owner: str, kind: str, required: bool = False) -> str | None:
        rows = [(rid, row) for rid, row in self.rels(owner).items()
                if row.get("Type", "").rsplit("/", 1)[-1] == kind]
        if not rows:
            if required:
                self.issue("MISSING_REQUIRED_RELATIONSHIP", "error", f"Missing {kind} relationship.", part=owner)
            return None
        if len(rows) != 1:
            self.issue("AMBIGUOUS_RELATIONSHIP", "error", f"Expected one {kind} relationship.", part=owner)
            return None
        return self.resolve(owner, rows[0][0], kind)

    def media(self, part: str) -> str | None:
        if part not in self.hash_cache:
            data = self.read(part, MAX_MEDIA_BYTES)
            self.hash_cache[part] = hashlib.sha256(data).hexdigest() if data is not None else None
        return self.hash_cache[part]

    def theme_fill(self, index: str, theme: str | None, context: dict) -> tuple[ET.Element, str] | None:
        try:
            number = int(index)
        except ValueError:
            self.issue("INVALID_THEME_FILL_INDEX", "error", "Theme fill index is not an integer.", **context)
            return None
        if number in {0, 1000}:
            return None
        if not theme:
            self.issue("MISSING_THEME", "error", "Cannot resolve an inherited theme fill.", **context)
            return None
        root = self.xml(theme)
        if root is None:
            return None
        path = "a:themeElements/a:fmtScheme/" + ("a:bgFillStyleLst" if number >= 1001 else "a:fillStyleLst")
        choices = root.find(path, NS)
        offset = number - (1001 if number >= 1001 else 1)
        if choices is None or offset < 0 or offset >= len(choices):
            self.issue("INVALID_THEME_FILL_INDEX", "error", "Theme fill reference cannot be resolved.", **context)
            return None
        return choices[offset], theme

    def blips(self, node: ET.Element, owner: str, shape_id: str, shape_name: str,
              scope: str, slide: dict, transforms: list, *, kind: str,
              relationship_owner: str | None = None, ordinal_start: int = 0) -> int:
        relationship_owner = relationship_owner or owner
        blips = list(node.iter(_tag(A, "blip")))
        for ordinal, blip in enumerate(blips, ordinal_start + 1):
            context = {"slide_id": slide["slide_id"], "page": slide["page"], "part": owner,
                       "shape_id": shape_id}
            representations = []
            refs = [(svg, "svg") for svg in blip.iter(_tag(SVG, "svgBlip"))]
            refs.append((blip, "fallback" if refs else "primary"))
            for reference, role in refs:
                linked = reference.get(_tag(R, "link"))
                if linked is not None:
                    self.issue("LINKED_IMAGE", "error", "Linked image has no stable embedded provenance; no network access attempted.",
                               relationship_id=linked, **context)
                embedded = reference.get(_tag(R, "embed"))
                if not embedded:
                    if linked is None:
                        self.issue("MISSING_IMAGE_REFERENCE", "error", "Image has no embedded or linked relationship.", **context)
                    continue
                part = self.resolve(relationship_owner, embedded, "image")
                digest = self.media(part) if part else None
                if digest is not None:
                    representation = {"sha256": digest, "media_part": part, "role": role,
                                      "relationship_id": embedded}
                    if not any(x["media_part"] == part for x in representations):
                        representations.append(representation)
            if not representations:
                continue
            # The SVG extension and raster fallback are alternate representations of
            # this same on-slide object, not two visible pictures.
            parent_map = {child: parent for parent in node.iter() for child in parent}
            parent = parent_map.get(blip)
            fill = parent if parent is not None and _local(parent.tag) in {"blipFill", "buBlip"} else None
            placement = {"transforms": transforms,
                         "fill_attributes": sorted(fill.attrib.items()) if fill is not None else [],
                         "fill_geometry": [_canonical(child) for child in fill
                                           if child.tag != _tag(A, "blip")] if fill is not None else [],
                         "blip_effects": [_canonical(child) for child in blip
                                          if child.tag != _tag(A, "extLst")]}
            primary = representations[0]
            slide["images"].append({
                "instance_id": f"{owner}#{shape_id}:{ordinal}",
                "sha256": primary["sha256"], "media_part": primary["media_part"],
                "shape_id": shape_id, "shape_name": shape_name, "scope": scope,
                "kind": kind, "owner_part": owner,
                "relationship_owner_part": relationship_owner,
                "representations": representations,
                "placement_signature": _sha_json(placement),
                "placement": placement,
            })
        # An SVG reference outside a normal a:blip is not silently ignored.
        covered_svg = {id(svg) for blip in blips for svg in blip.iter(_tag(SVG, "svgBlip"))}
        if any(id(svg) not in covered_svg for svg in node.iter(_tag(SVG, "svgBlip"))):
            self.issue("UNSUPPORTED_SVG_PLACEMENT", "error", "SVG reference is outside a supported picture blip.",
                       part=owner, slide_id=slide["slide_id"], shape_id=shape_id)
        return ordinal_start + len(blips)

    def shape_tree(self, root: ET.Element, owner: str, scope: str, slide: dict, theme: str | None):
        tree = root.find("p:cSld/p:spTree", NS)
        if tree is None:
            self.issue("MISSING_SHAPE_TREE", "error", "Slide layer has no shape tree.", part=owner)
            return
        seen_ids = set()

        def walk(container: ET.Element, transforms: list, ancestor_hidden: bool = False):
            for shape in container:
                local = _local(shape.tag)
                if local in {"nvGrpSpPr", "grpSpPr", "extLst"}:
                    continue
                if shape.tag == _tag(MC, "AlternateContent"):
                    self.issue("UNSUPPORTED_ALTERNATE_CONTENT", "error",
                               "AlternateContent branches need rendering/manual inspection; not counted twice as images.",
                               part=owner, slide_id=slide["slide_id"])
                    continue
                if shape.tag not in {_tag(P, name) for name in SHAPES}:
                    self.issue("UNSUPPORTED_SHAPE", "error", "Unrecognized shape-tree content may contain visual resources.",
                               part=owner, slide_id=slide["slide_id"], element=shape.tag)
                    continue
                nv = _shape_nv(shape)
                shape_id = nv.get("id", "") if nv is not None else ""
                name = nv.get("name", "") if nv is not None else ""
                if not shape_id or shape_id in seen_ids:
                    self.issue("DUPLICATE_OR_MISSING_SHAPE_ID", "error", "Shape IDs must be unique within a layer.",
                               part=owner, slide_id=slide["slide_id"], shape_id=shape_id)
                seen_ids.add(shape_id)
                if scope == "slide":
                    slide["shape_ids"].append(shape_id)
                hidden = ancestor_hidden or (nv is not None and _bool(nv.get("hidden"), False))
                inherited_placeholder = scope != "slide" and _placeholder(shape)
                geometry = transforms + [_canonical(_transform(shape))]
                if scope == "slide" and not hidden and local in {"sp", "cxnSp", "grpSp"}:
                    # Include text, preset/custom geometry, arrowheads, connection
                    # endpoints and group children. Shape IDs alone approve none of these.
                    slide["native_shapes"].append({
                        "object_id": f"{owner}#{shape_id}", "shape_id": shape_id,
                        "shape_name": name, "scope": scope, "owner_part": owner,
                        "shape_type": local, "content_signature": _sha_json(_canonical_native_shape(shape)),
                        "placement_signature": _sha_json(geometry)})
                if local == "grpSp":
                    walk(shape, geometry, hidden or inherited_placeholder)
                    continue
                if hidden or inherited_placeholder:
                    if inherited_placeholder and not hidden and any(True for _ in shape.iter(_tag(A, "blip"))):
                        self.issue("UNSUPPORTED_PLACEHOLDER_IMAGE_INHERITANCE", "error",
                                   "Layout/master placeholder image inheritance needs separate visual review; template placeholders are not counted as visible pictures.",
                                   part=owner, slide_id=slide["slide_id"], shape_id=shape_id)
                    continue
                context = {"part": owner, "slide_id": slide["slide_id"], "shape_id": shape_id}
                if local == "contentPart":
                    self.issue("UNSUPPORTED_CONTENT_PART", "error", "Content parts may contain additional visual resources.", **context)
                    continue
                for element in shape.iter():
                    if element.tag == _tag(MC, "AlternateContent"):
                        self.issue("UNSUPPORTED_ALTERNATE_CONTENT", "error", "Shape contains alternate representations that need manual inspection.", **context)
                    elif _local(element.tag) in {"oleObj", "videoFile", "audioFile", "media", "control"}:
                        self.issue("UNSUPPORTED_EMBEDDED_OBJECT", "error",
                                   "Embedded media/OLE/control may contain uncounted visible content.", element=element.tag, **context)
                if local == "graphicFrame":
                    graphic_data = shape.find("a:graphic/a:graphicData", NS)
                    if graphic_data is not None and graphic_data.get("uri") == C:
                        self.native_chart(graphic_data, owner, shape_id, name, scope, slide, geometry)
                    elif graphic_data is None or graphic_data.get("uri") != TABLE_URI:
                        self.issue("UNSUPPORTED_GRAPHIC_OBJECT", "error",
                                   "SmartArt, extended chart or another graphic object is unsupported for source review.",
                                   graphic_uri=graphic_data.get("uri", "") if graphic_data is not None else "", **context)
                    else:
                        self.native_table(graphic_data, owner, shape_id, name, scope, slide, geometry)
                body = shape.find("p:txBody", NS)
                if body is not None:
                    text = _text_body(body)
                    if text.strip():
                        slide["texts"].append({"shape_id": shape_id, "name": name, "text": text,
                                               "scope": scope, "owner_part": owner, "kind": "text"})
                count = self.blips(shape, owner, shape_id, name, scope, slide, geometry,
                                   kind="picture" if local == "pic" else "shape_fill")
                if local == "pic" and not count:
                    self.issue("MISSING_PICTURE_BLIP", "error", "Picture has no supported image blip.", **context)
                properties = shape.find("p:spPr", NS)
                own_fill = properties is not None and any(child.tag in FILL_TAGS for child in properties)
                style_ref = shape.find("p:style/a:fillRef", NS)
                if not own_fill and style_ref is not None:
                    fill = self.theme_fill(style_ref.get("idx", ""), theme, context)
                    if fill:
                        self.blips(fill[0], owner, shape_id, name, scope, slide, geometry,
                                   kind="theme_fill", relationship_owner=fill[1], ordinal_start=count)
                if _placeholder(shape) and _transform(shape) is None:
                    self.issue("INHERITED_PLACEHOLDER_GEOMETRY", "warning",
                               "Placeholder geometry comes from the layout; inspect its actual placement after layout changes.", **context)

        walk(tree, [_canonical(tree.find("p:grpSpPr/a:xfrm", NS))])
        if root.find("p:timing", NS) is not None:
            self.issue("ANIMATION_REQUIRES_VISUAL_REVIEW", "warning",
                       "Inventory includes declared shapes; animation visibility is not evaluated.", part=owner, slide_id=slide["slide_id"])

    def native_table(self, graphic_data: ET.Element, owner: str, shape_id: str,
                     name: str, scope: str, slide: dict, geometry: list):
        """Record a real native table, never a graphic merely labelled as one.

        The content signature covers displayed cell text and merge attributes;
        placement covers the frame/group geometry and all row/column dimensions.
        Neither signature establishes the scientific accuracy of a table.
        """
        context = {"part": owner, "slide_id": slide["slide_id"], "shape_id": shape_id}
        tables = graphic_data.findall("a:tbl", NS)
        if len(tables) != 1 or len(graphic_data) != 1:
            self.issue("INVALID_NATIVE_TABLE", "error", "Table graphicData must contain exactly one DrawingML table.", **context)
            return
        table = tables[0]
        allowed = {_tag(A, tag) for tag in ("tblPr", "tblGrid", "tr", "extLst")}
        if any(child.tag not in allowed for child in table):
            self.issue("INVALID_NATIVE_TABLE", "error", "Table contains unsupported structural children.", **context)
            return
        grid = table.find("a:tblGrid", NS)
        row_nodes = table.findall("a:tr", NS)
        if grid is None or not len(grid) or not row_nodes or any(child.tag != _tag(A, "gridCol") for child in grid):
            self.issue("INVALID_NATIVE_TABLE", "error", "Table needs a nonempty column grid and rows.", **context)
            return
        rows, merges = [], []
        try:
            column_widths = [int(column.get("w", "")) for column in grid]
            row_heights = [int(row.get("h", "")) for row in row_nodes]
            if min(column_widths + row_heights) <= 0:
                raise ValueError("nonpositive dimensions")
            for row_number, row in enumerate(row_nodes):
                cell_nodes = row.findall("a:tc", NS)
                if len(cell_nodes) != len(grid) or any(child.tag not in {_tag(A, "tc"), _tag(A, "extLst")} for child in row):
                    raise ValueError("row cell count does not match column grid")
                row_text, row_merges = [], []
                for column_number, cell in enumerate(cell_nodes):
                    bodies = cell.findall("a:txBody", NS)
                    if len(bodies) != 1:
                        raise ValueError("cell must contain exactly one text body")
                    if any(child.tag not in {_tag(A, "txBody"), _tag(A, "tcPr"), _tag(A, "extLst")} for child in cell):
                        raise ValueError("unsupported cell content")
                    span_x, span_y = int(cell.get("gridSpan", "1")), int(cell.get("rowSpan", "1"))
                    if span_x < 1 or span_y < 1 or column_number + span_x > len(grid) or row_number + span_y > len(row_nodes):
                        raise ValueError("cell span lies outside the table")
                    row_text.append(_text_body(bodies[0]))
                    row_merges.append({"gridSpan": span_x, "rowSpan": span_y,
                                       "hMerge": _bool(cell.get("hMerge"), False),
                                       "vMerge": _bool(cell.get("vMerge"), False)})
                rows.append(row_text)
                merges.append(row_merges)
        except ValueError as exc:
            self.issue("INVALID_NATIVE_TABLE", "error", f"Cannot reliably inventory table: {exc}.", **context)
            return
        if scope != "slide":
            self.issue("UNSUPPORTED_INHERITED_NATIVE_TABLE", "error",
                       "An inherited table needs explicit layer-aware provenance review; slide shape IDs alone are ambiguous.", **context)
        record = {"object_id": f"{owner}#{shape_id}", "shape_id": shape_id, "shape_name": name,
                  "scope": scope, "owner_part": owner, "rows": rows, "merges": merges,
                  "row_count": len(rows), "column_count": len(grid),
                  "content_signature": _sha_json({"rows": rows, "merges": merges}),
                  "placement_signature": _sha_json({"transforms": geometry,
                      "column_widths": column_widths, "row_heights": row_heights})}
        slide["tables"].append(record)
        text = "\n".join("\t".join(row) for row in rows)
        if text.strip():
            slide["texts"].append({"shape_id": shape_id, "name": name, "text": text,
                                   "scope": scope, "owner_part": owner, "kind": "table"})

    def chart_workbook(self, part: str) -> dict | None:
        """Hash and inspect a bounded embedded XLSX, without opening or executing it.

        This is a package/reference check, not Excel calculation or cache-to-cell
        reconciliation. Re-saving the workbook changes its hash and needs review.
        """
        data = self.read(part, MAX_MEDIA_BYTES)
        if data is None:
            return None
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                infos = package.infolist()
                if len(infos) > 5000 or sum(i.file_size for i in infos) > 64 * 1024 * 1024:
                    raise ValueError("embedded workbook exceeds bounded inspection limits")
                nested = _Reader(package, self.result)
                office = nested.related("", "officeDocument", required=True)
                root = nested.xml(office) if office else None
                if root is None or root.tag != _tag(X, "workbook"):
                    raise ValueError("embedded package is not a Transitional XLSX workbook")
                sheets = root.find(_tag(X, "sheets"))
                if sheets is None or not len(sheets):
                    raise ValueError("embedded workbook has no sheets")
                for sheet in sheets:
                    target = nested.resolve(office, sheet.get(_tag(R, "id"), ""), "worksheet")
                    sheet_root = nested.xml(target) if target else None
                    if sheet_root is None or sheet_root.tag != _tag(X, "worksheet"):
                        raise ValueError("embedded workbook has a missing or invalid worksheet")
                for name in nested.parts:
                    if name.endswith(".rels"):
                        owner = ("" if name == "_rels/.rels" else
                                 posixpath.join(posixpath.dirname(posixpath.dirname(name)),
                                                posixpath.basename(name)[:-5]))
                        for rid in nested.rels(owner):
                            nested.resolve(owner, rid)  # Every link must stay inside this XLSX.
                    elif name.endswith(".xml"):
                        current = nested.xml(name)
                        if current is not None:
                            for node in current.iter():
                                if _local(node.tag) in {"externalReferences", "externalLink", "oleObject", "control"}:
                                    raise ValueError("external/embedded workbook objects are unsupported")
                                if node.tag == _tag(X, "f") and re.search(r"\[|(?:https?|file):|\|", node.text or "", re.I):
                                    raise ValueError("external or dynamic workbook formula requires separate review")
                    else:
                        # No VBA, image drawings, OLE, encrypted or opaque payloads.
                        raise ValueError("embedded workbook contains unsupported non-XML resources")
        except (ValueError, OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
            self.issue("UNSUPPORTED_CHART_WORKBOOK", "error", str(exc), part=part)
            return None
        return {"part": part, "sha256": hashlib.sha256(data).hexdigest()}

    def native_chart(self, graphic_data: ET.Element, owner: str, shape_id: str,
                     name: str, scope: str, slide: dict, geometry: list):
        """Inventory classic chart XML plus its sole optional embedded workbook.

        Unsupported extensions, image fills and ancillary chart parts are hard
        errors. Never claim completeness while silently dropping their resources.
        """
        context = {"part": owner, "slide_id": slide["slide_id"], "shape_id": shape_id}
        refs = graphic_data.findall("c:chart", NS)
        if len(refs) != 1 or len(graphic_data) != 1:
            self.issue("INVALID_NATIVE_CHART", "error", "Chart graphicData must contain one classic chart reference.", **context)
            return
        rid = refs[0].get(_tag(R, "id"), "")
        part = self.resolve(owner, rid, "chart")
        root = self.xml(part) if part else None
        if root is None:
            return
        if root.tag != _tag(C, "chartSpace"):
            self.issue("INVALID_NATIVE_CHART", "error", "Expected classic chartSpace root.", chart_part=part, **context)
            return
        supported = {"areaChart", "area3DChart", "barChart", "bar3DChart", "bubbleChart",
                     "doughnutChart", "lineChart", "line3DChart", "ofPieChart", "pieChart",
                     "pie3DChart", "radarChart", "scatterChart", "stockChart", "surfaceChart", "surface3DChart"}
        plot = root.find("c:chart/c:plotArea", NS)
        if plot is None or not any(child.tag in {_tag(C, t) for t in supported} for child in plot):
            self.issue("INVALID_NATIVE_CHART", "error", "Classic chart needs a supported plot area.", chart_part=part, **context)
            return
        unsupported = False
        for node in root.iter():
            namespace = node.tag.split("}", 1)[0][1:] if node.tag.startswith("{") else ""
            if (namespace not in {C, A} or _local(node.tag) in {"extLst", "blip", "svgBlip", "userShapes", "pivotSource"}
                    or any(key.startswith("{" + R + "}") and not
                           (node.tag == _tag(C, "externalData") and key == _tag(R, "id")) for key in node.attrib)):
                unsupported = True
            if node.tag == _tag(C, "f") and re.search(r"\[|(?:https?|file):|\|", node.text or "", re.I):
                unsupported = True
        if unsupported:
            self.issue("UNSUPPORTED_CHART_CONTENT", "error",
                       "Chart extensions, images, external formulas or additional resource references need separate review.",
                       chart_part=part, **context)
            return
        series = list(plot.iter(_tag(C, "ser")))
        if not series or any(not any(node.tag in {_tag(C, t) for t in
                ("numCache", "numLit")} for node in item.iter()) for item in series):
            self.issue("UNSUPPORTED_UNCACHED_CHART", "error",
                       "Each series needs numeric cached/literal values; workbook-only or empty plots need separate review.",
                       chart_part=part, **context)
            return
        try:
            for cache in root.iter():
                if cache.tag not in {_tag(C, t) for t in ("numCache", "numLit", "strCache", "strLit")}:
                    continue
                points = cache.findall("c:pt", NS)
                indices = [int(point.get("idx", "")) for point in points]
                count_node = cache.find("c:ptCount", NS)
                count = int(count_node.get("val", "")) if count_node is not None else None
                if len(indices) != len(set(indices)) or any(i < 0 for i in indices) or (count is not None and (count < 0 or any(i >= count for i in indices))):
                    raise ValueError("invalid or duplicate cached point indices")
                for point in points:
                    values = point.findall("c:v", NS)
                    if len(values) != 1:
                        raise ValueError("cached point must have one value")
                    if cache.tag in {_tag(C, "numCache"), _tag(C, "numLit")} and not math.isfinite(float(values[0].text or "")):
                        raise ValueError("nonfinite cached numeric value")
        except ValueError as exc:
            self.issue("INVALID_CHART_CACHE", "error", str(exc), chart_part=part, **context)
            return
        data_nodes = root.findall("c:externalData", NS)
        if len(data_nodes) > 1:
            self.issue("INVALID_NATIVE_CHART", "error", "Chart has multiple externalData elements.", chart_part=part, **context)
            return
        expected_ids = {node.get(_tag(R, "id"), "") for node in data_nodes}
        relationships = self.rels(part)
        workbooks = []
        for chart_rid, relation in relationships.items():
            target = self.resolve(part, chart_rid)  # Reject external, missing and unsafe targets even if unused.
            if chart_rid not in expected_ids or relation.get("Type") != f"{R}/package":
                self.issue("UNSUPPORTED_CHART_RELATIONSHIP", "error",
                           "Only an explicitly referenced embedded XLSX package is supported.", chart_part=part,
                           relationship_id=chart_rid, **context)
            elif target:
                if not target.lower().endswith(".xlsx"):
                    self.issue("UNSUPPORTED_CHART_WORKBOOK", "error", "Only embedded .xlsx workbooks are supported.", part=target)
                else:
                    workbook = self.chart_workbook(target)
                    if workbook:
                        workbooks.append({**workbook, "relationship_id": chart_rid})
        for missing in expected_ids - relationships.keys():
            self.resolve(part, missing, "package")
        if scope != "slide":
            self.issue("UNSUPPORTED_INHERITED_NATIVE_CHART", "error",
                       "Inherited charts need layer-aware registration, not slide-only shape selectors.", **context)
        caches = [_canonical(node) for node in root.iter()
                  if node.tag in {_tag(C, t) for t in ("numCache", "strCache", "numLit", "strLit", "multiLvlStrCache", "f")}]
        slide["charts"].append({
            "object_id": f"{owner}#{shape_id}", "shape_id": shape_id, "shape_name": name,
            "scope": scope, "owner_part": owner, "chart_part": part, "relationship_id": rid,
            "chart_sha256": self.media(part), "workbooks": workbooks,
            "content_signature": _sha_json({"chart_part": part, "xml": _canonical(root),
                                             "relationships": relationships, "workbooks": workbooks}),
            "data_signature": _sha_json(caches), "workbook_signature": _sha_json(workbooks),
            "placement_signature": _sha_json({"owner_part": owner, "shape_id": shape_id,
                                                "chart_part": part, "relationship_id": rid, "transforms": geometry})})

    def build(self):
        presentation = self.related("", "officeDocument", required=True)
        if not presentation:
            return
        root = self.xml(presentation)
        if root is None:
            return
        if root.tag != _tag(P, "presentation"):
            self.issue("UNSUPPORTED_PRESENTATION_NAMESPACE", "error", "Expected Transitional PresentationML root.", part=presentation)
            return
        ids = root.find("p:sldIdLst", NS)
        if ids is None:
            self.issue("MISSING_SLIDE_LIST", "error", "Presentation has no slide-ID list.", part=presentation)
            return
        self.result["slide_count"] = len(ids)
        known_ids, known_parts = set(), set()
        for page, item in enumerate(ids, 1):
            sid = item.get("id", "")
            if item.tag != _tag(P, "sldId") or not re.fullmatch(r"[0-9]+", sid) or sid in known_ids:
                self.issue("INVALID_SLIDE_ID", "error", "Slide IDs must be numeric, nonempty and unique.", page=page, slide_id=sid)
            known_ids.add(sid)
            part = self.resolve(presentation, item.get(_tag(R, "id"), ""), "slide")
            if not part:
                continue
            if part in known_parts:
                self.issue("DUPLICATE_SLIDE_PART", "error", "Two list entries reference the same slide part.", page=page, part=part)
            known_parts.add(part)
            layer = self.xml(part)
            if layer is None:
                continue
            if layer.tag != _tag(P, "sld"):
                self.issue("INVALID_SLIDE_ROOT", "error", "Slide relationship does not point to a supported slide.", part=part)
                continue
            slide = {"slide_id": sid, "part": part, "page": page,
                     "hidden": not _bool(layer.get("show")), "texts": [], "shape_ids": [],
                     "images": [], "tables": [], "charts": [], "native_shapes": []}
            self.result["slides"].append(slide)
            layout_part = self.related(part, "slideLayout", required=True)
            layout = self.xml(layout_part) if layout_part else None
            master_part = self.related(layout_part, "slideMaster", required=True) if layout_part else None
            master = self.xml(master_part) if master_part else None
            theme = self.related(master_part, "theme") if master_part else None
            layers = [(layer, part, "slide")]
            if layout is not None:
                if layout.tag != _tag(P, "sldLayout"):
                    self.issue("INVALID_LAYOUT_ROOT", "error", "Layout part has an unsupported root.", part=layout_part)
                else:
                    layers.append((layout, layout_part, "layout"))
            if master is not None:
                if master.tag != _tag(P, "sldMaster"):
                    self.issue("INVALID_MASTER_ROOT", "error", "Master part has an unsupported root.", part=master_part)
                else:
                    layers.append((master, master_part, "master"))
            for _, owner, _ in layers:
                if any(row.get("Type", "").endswith("/themeOverride") for row in self.rels(owner).values()):
                    self.issue("UNSUPPORTED_THEME_OVERRIDE", "error", "Theme overrides may change image fills; review is required.", part=owner, slide_id=sid)
            # Background inheritance is independent of showMasterSp. The first
            # explicit background wins, even when it is a solid/no-fill background.
            for current, owner, scope in layers:
                background = current.find("p:cSld/p:bg", NS)
                if background is None:
                    continue
                self.blips(background, owner, "background", "Background", scope, slide, [], kind="background")
                reference = background.find("p:bgRef", NS)
                if reference is not None:
                    fill = self.theme_fill(reference.get("idx", ""), theme, {"part": owner, "slide_id": sid})
                    if fill:
                        self.blips(fill[0], owner, "background", "Background", scope, slide, [],
                                   kind="background", relationship_owner=fill[1])
                break
            # PowerPoint hides layout + master inherited shapes when the slide's
            # showMasterSp is false; layout's false hides master shapes only.
            for current, owner, scope in reversed(layers):
                if scope != "slide" and not _bool(layer.get("showMasterSp")):
                    continue
                if scope == "master" and layout is not None and not _bool(layout.get("showMasterSp")):
                    continue
                self.shape_tree(current, owner, scope, slide, theme)
            identities = [image["instance_id"] for image in slide["images"]]
            if len(identities) != len(set(identities)):
                self.issue("DUPLICATE_IMAGE_INSTANCE", "error", "Image instance identifiers are ambiguous.", slide_id=sid, page=page)


def inventory(pptx: Path) -> dict:
    """Return slide order, native text, visible-layer pictures and explicit issues.

    Fatal file/package errors are returned as error issues rather than as an empty
    successful inventory. No file inside or outside the PPTX is changed.
    """
    pptx = Path(pptx)
    result = {"pptx_sha256": "", "slide_count": 0, "slides": [], "issues": []}
    try:
        digest = hashlib.sha256()
        with pptx.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        result["pptx_sha256"] = digest.hexdigest()
        with zipfile.ZipFile(pptx, "r") as archive:
            _Reader(archive, result).build()
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, ValueError, RecursionError) as exc:
        result["issues"].append({"code": "UNREADABLE_PPTX", "severity": "error", "message": str(exc)})
    return result


if __name__ == "__main__":
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pptx", type=Path)
    args = parser.parse_args()
    report = inventory(args.pptx)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(1 if any(issue["severity"] == "error" for issue in report["issues"]) else 0)
