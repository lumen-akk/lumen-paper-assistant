/**
 * Small, host-injected artifact-tool layout helpers. Units are CSS px.
 * No file/runtime lookup, export, scientific inference, crop, or text shrinking.
 * Estimates are deliberately conservative heuristics, NOT actual font metrics.
 */

const ROLES = ['chapter', 'topic', 'body', 'caption'];
const COVER_ROLES = ['english', 'chinese', 'publication'];
const HEX = /^#[0-9a-f]{6}(?:[0-9a-f]{2})?$/i;
const EPSILON = 1e-7;
const DEFAULT_DISPLAY_PIXELS = Object.freeze({width: 1920, height: 1080});
const RASTER_CONTENT_TYPES = new Set(['image/png', 'image/jpeg', 'image/jpg', 'image/webp',
  'image/gif', 'image/bmp', 'image/tiff', 'image/avif']);

function requireThat(condition, message) {
  if (!condition) throw new Error(`report_layout: ${message}`);
}
function positive(value, label) {
  requireThat(Number.isFinite(value) && value > 0, `${label} must be a positive finite number.`);
}
function nonempty(value, label) {
  requireThat(typeof value === 'string' && value.trim().length > 0, `${label} must be a nonempty string.`);
}
function color(value, label) {
  requireThat(typeof value === 'string' && HEX.test(value), `${label} must be a #RRGGBB or #RRGGBBAA color.`);
}

/** Check the shared design schema; return a detached copy for stable reuse. */
export function validateDesign(design) {
  requireThat(design && typeof design === 'object', 'design is required.');
  positive(design.canvas?.width, 'canvas.width');
  positive(design.canvas?.height, 'canvas.height');
  for (const key of ['margin', 'gap']) {
    requireThat(Number.isFinite(design[key]) && design[key] >= 0, `${key} must be finite and nonnegative.`);
  }
  requireThat(2 * design.margin < Math.min(design.canvas.width, design.canvas.height), 'margin leaves no usable canvas.');
  requireThat(design.gap < Math.min(design.canvas.width, design.canvas.height) - 2 * design.margin,
    'gap must be smaller than the shortest usable canvas dimension.');
  nonempty(design.font_family, 'font_family');
  for (const key of ['ink', 'accent', 'muted']) color(design.colors?.[key], `colors.${key}`);
  const text_roles = {};
  for (const key of ROLES) {
    const role = design.text_roles?.[key];
    positive(role?.size, `text_roles.${key}.size`);
    positive(role?.leading, `text_roles.${key}.leading`);
    text_roles[key] = {size: role.size, leading: role.leading};
  }
  let primary = 'chapter';
  if ('title_hierarchy' in design) {
    const hierarchy = design.title_hierarchy;
    requireThat(hierarchy && typeof hierarchy === 'object' && !Array.isArray(hierarchy),
      'title_hierarchy must be an object.');
    requireThat(Object.keys(hierarchy).length === 2 && 'primary' in hierarchy && 'basis' in hierarchy,
      'title_hierarchy requires only primary and basis.');
    requireThat(['chapter', 'topic'].includes(hierarchy.primary), 'title_hierarchy.primary must be chapter or topic.');
    nonempty(hierarchy.basis, 'title_hierarchy.basis');
    primary = hierarchy.primary;
  }
  const secondary = primary === 'chapter' ? 'topic' : 'chapter';
  requireThat(text_roles[primary].size > text_roles[secondary].size,
    `${primary} size must be strictly greater than ${secondary} size.`);
  let cover_text_roles;
  if ('cover_text_roles' in design) {
    const supplied = design.cover_text_roles;
    requireThat(supplied && typeof supplied === 'object' && !Array.isArray(supplied)
      && Object.keys(supplied).length === COVER_ROLES.length
      && COVER_ROLES.every(key => key in supplied),
    'cover_text_roles requires english, chinese and publication.');
    cover_text_roles = {};
    for (const key of COVER_ROLES) {
      const role = supplied[key];
      requireThat(role && typeof role === 'object' && !Array.isArray(role)
        && Object.keys(role).every(field => ['size', 'leading', 'font_family'].includes(field)),
      `cover_text_roles.${key} accepts only size, leading and optional font_family.`);
      positive(role.size, `cover_text_roles.${key}.size`);
      positive(role.leading, `cover_text_roles.${key}.leading`);
      if ('font_family' in role) nonempty(role.font_family, `cover_text_roles.${key}.font_family`);
      cover_text_roles[key] = {...role};
    }
    requireThat(cover_text_roles.english.size > cover_text_roles.chinese.size,
      'cover English size must be strictly greater than cover Chinese size.');
  }
  return {
    canvas: {...design.canvas}, margin: design.margin, gap: design.gap,
    font_family: design.font_family, colors: {...design.colors}, text_roles,
    ...('title_hierarchy' in design ? {title_hierarchy: {...design.title_hierarchy}} : {}),
    ...(cover_text_roles ? {cover_text_roles} : {}),
  };
}

/** Convert [x, y, width, height] into the artifact-tool position shape. */
export function checkedBox(box, canvas, label = 'box') {
  requireThat(Array.isArray(box) && box.length === 4 && box.every(Number.isFinite), `${label} must be [x, y, width, height], all finite.`);
  positive(canvas?.width, 'canvas.width');
  positive(canvas?.height, 'canvas.height');
  const [left, top, width, height] = box;
  requireThat(left >= 0 && top >= 0 && width > 0 && height > 0, `${label} needs nonnegative coordinates and positive dimensions.`);
  requireThat(left + width <= canvas.width + EPSILON && top + height <= canvas.height + EPSILON,
    `${label} extends beyond the ${canvas.width} x ${canvas.height} canvas.`);
  return {left, top, width, height};
}

function glyphUnits(char) {
  if (/\p{Mark}/u.test(char) || char === '\u200d' || char === '\ufe0f') return 0;
  if (char === '\t') return 2.4;
  if (/\s/u.test(char)) return 0.4;
  if (/[ilI1.,:;'!|]/u.test(char)) return 0.4;
  if (/[MW@#%]/u.test(char)) return 0.95;
  if (/[A-Z0-9]/u.test(char)) return 0.75;
  if (/[a-z]/u.test(char)) return 0.65;
  if (/\p{Script=Han}|\p{Script=Hiragana}|\p{Script=Katakana}|\p{Script=Hangul}/u.test(char)) return 1.05;
  return 1.1;
}

/**
 * Estimate wrapping without changing the supplied text. ASCII words stay whole;
 * a word wider than the box is reported instead of silently cut or shrunk.
 * Explicit line breaks (including blank lines) are retained in the estimate.
 */
export function estimateText(text, {width, size, leading = 1.2, safety = 1.12} = {}) {
  requireThat(typeof text === 'string', 'text must be a string.');
  positive(width, 'text width');
  positive(size, 'text size');
  positive(leading, 'text leading');
  requireThat(Number.isFinite(safety) && safety >= 1, 'text safety must be finite and at least 1.');
  const measure = value => Array.from(value).reduce((sum, char) => sum + glyphUnits(char), 0) * size * safety;
  const lines = [];
  for (const paragraph of text.replace(/\r\n?/g, '\n').split('\n')) {
    const tokens = paragraph.match(/[A-Za-z0-9][A-Za-z0-9_./:%+\-]*|[^\r\n]/gu) ?? [];
    let current = '', currentWidth = 0;
    for (const token of tokens) {
      const tokenWidth = measure(token);
      if (current && currentWidth + tokenWidth > width) {
        lines.push({text: current, width: currentWidth});
        current = ''; currentWidth = 0;
      }
      current += token; currentWidth += tokenWidth;
    }
    lines.push({text: current, width: currentWidth});
  }
  const lineHeight = size * leading;
  return {
    method: 'conservative-character-estimate', actualFontMetrics: false,
    lines, lineCount: lines.length, lineHeight,
    height: lines.length * lineHeight * safety,
    maxLineWidth: Math.max(...lines.map(line => line.width)),
    widthOverflow: lines.some(line => line.width > width + EPSILON),
  };
}

/** Preserve the full source image and aspect ratio inside a checked target box. */
export function containImageBox(source, box, canvas) {
  positive(source?.width, 'source image width');
  positive(source?.height, 'source image height');
  const target = checkedBox(box, canvas, 'image target');
  const scale = Math.min(target.width / source.width, target.height / source.height);
  const width = source.width * scale, height = source.height * scale;
  requireThat(Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0,
    'source image dimensions cannot produce a finite positive contain box.');
  return {left: target.left + (target.width - width) / 2, top: target.top + (target.height - height) / 2, width, height};
}

function pixelPair(value, label) {
  requireThat(Array.isArray(value) && value.length === 2, `${label} must be [width, height].`);
  value.forEach((number, i) => positive(number, `${label}[${i}]`));
}

/** Validate source-quality metadata, never substituting rendered PNG size for native detail. */
export function validateImageQuality(quality) {
  if (quality === undefined) return undefined;
  requireThat(quality && typeof quality === 'object' && !Array.isArray(quality), 'image quality must be an object.');
  requireThat(quality.schema_version === 1, 'image quality schema_version must be 1.');
  requireThat(['raster', 'vector', 'mixed', 'unknown'].includes(quality.source_kind), 'image quality source_kind is invalid.');
  requireThat(Array.isArray(quality.regions), 'image quality regions must be an array.');
  requireThat(Array.isArray(quality.issues), 'image quality issues must be an array.');
  requireThat(quality.source_kind !== 'vector' || quality.regions.length === 0,
    'vector source quality cannot contain raster regions; classify a mixed source as mixed.');
  quality.regions.forEach((region, i) => {
    const label = `image quality regions[${i}]`;
    requireThat(region && typeof region === 'object' && !Array.isArray(region), `${label} must be an object.`);
    const f = region.box_fraction;
    requireThat(Array.isArray(f) && f.length === 4 && f.every(Number.isFinite),
      `${label}.box_fraction must be [left, top, width, height], all finite.`);
    requireThat(f[0] >= 0 && f[1] >= 0 && f[2] > 0 && f[3] > 0 &&
      f[0] + f[2] <= 1 + EPSILON && f[1] + f[3] <= 1 + EPSILON,
    `${label}.box_fraction must describe a positive region inside the crop.`);
    pixelPair(region.native_pixels, `${label}.native_pixels`);
    pixelPair(region.effective_crop_pixels, `${label}.effective_crop_pixels`);
    region.native_pixels.forEach((pixels, axis) => {
      const equivalent = pixels / f[axis + 2];
      const expected = region.effective_crop_pixels[axis];
      // Match Python's coordinate/rounding tolerance; this is geometry metadata,
      // never evidence that source text or experimental detail is visually clear.
      requireThat(Number.isFinite(equivalent) && Math.abs(equivalent - expected) <= Math.max(1, Math.max(equivalent, expected) * 0.015),
        `${label}: native_pixels must equal effective_crop_pixels multiplied by the region's width/height fraction.`);
    });
  });
  quality.issues.forEach((issue, i) => {
    if (typeof issue === 'string') nonempty(issue, `image quality issues[${i}]`);
    else {
      requireThat(issue && typeof issue === 'object' && !Array.isArray(issue), `image quality issues[${i}] must be a string or issue object.`);
      nonempty(issue.code, `image quality issues[${i}].code`);
      nonempty(issue.message, `image quality issues[${i}].message`);
    }
  });
  return quality;
}

/**
 * Pure early screening, not a sharpness/legibility verdict. The complete slide is
 * fitted to a pixel viewport with letterboxing. Region metadata must refer to
 * the supplied, final crop; it cannot be reconstructed from output PNG pixels.
 */
export function estimateImageQuality({source, position, canvas, contentType, quality,
  displayPixels = DEFAULT_DISPLAY_PIXELS, name = 'Image'} = {}) {
  positive(source?.width, 'source image width'); positive(source?.height, 'source image height');
  checkedBox([position?.left, position?.top, position?.width, position?.height], canvas, 'image position');
  positive(displayPixels?.width, 'displayPixels.width'); positive(displayPixels?.height, 'displayPixels.height');
  nonempty(contentType, 'image contentType'); nonempty(name, 'image name');
  validateImageQuality(quality);
  const displayScale = Math.min(displayPixels.width / canvas.width, displayPixels.height / canvas.height);
  const slidePixels = [canvas.width * displayScale, canvas.height * displayScale];
  const displayAssumption = {
    viewport_pixels: [displayPixels.width, displayPixels.height], slide_pixels: slidePixels,
    letterbox_offset: [(displayPixels.width - slidePixels[0]) / 2, (displayPixels.height - slidePixels[1]) / 2],
    fit: 'contain', scale: displayScale,
  };
  const displaySize = [position.width * displayScale, position.height * displayScale];
  const warnings = [];
  const add = (code, details) => warnings.push({code, name, severity: 'warning', display_assumption: displayAssumption, ...details});
  const sampling = (pixels, nativePixels) => ({display_pixels: pixels, available_pixels: [...nativePixels],
    axis_scale: pixels.map((value, i) => value / nativePixels[i]),
    max_scale: Math.max(...pixels.map((value, i) => value / nativePixels[i]))});
  const warnScale = (code, record, details = {}) => {
    if (record.max_scale > 1.25) add(code, {...details, sampling: record,
      severity: record.max_scale >= 1.5 ? 'strong-warning' : 'warning',
      action: 'Inspect the final slide at the stated display size; obtain a higher-quality source or reconsider placement. Increasing export DPI cannot recover missing native detail.'});
  };
  const mime = contentType.split(';', 1)[0].trim().toLowerCase();
  let outputSampling = null;
  if (RASTER_CONTENT_TYPES.has(mime)) {
    outputSampling = sampling(displaySize, [source.width, source.height]);
    warnScale('IMAGE_OUTPUT_UPSCALE', outputSampling);
  } else {
    add('IMAGE_VECTOR_OR_UNKNOWN_FORMAT_REVIEW', {
      content_type: mime,
      action: 'Inspect embedded bitmaps and the actual PPTX fallback/render. SVG or another nominal vector format does not prove that all content remains vector; source width/height may be viewport units, not fallback pixel counts.'});
  }
  if (!quality || quality.source_kind === 'unknown') add('IMAGE_SOURCE_QUALITY_UNKNOWN', {
    action: 'Inspect the original PDF/image and attach source_quality metadata; output PNG dimensions alone do not establish native detail.'});
  if (quality && ['raster', 'mixed'].includes(quality.source_kind) && quality.regions.length === 0) {
    add('IMAGE_NATIVE_REGIONS_MISSING', {action: 'Raster content was reported without native pixel regions; inspect the source and record the cropped native detail before accepting image quality.'});
  }
  const regions = (quality?.regions ?? []).map((region, index) => {
    const pixels = [displaySize[0] * region.box_fraction[2], displaySize[1] * region.box_fraction[3]];
    // native_pixels describes only this intersected region; effective_crop_pixels
    // describes the whole crop at the same sampling density. Never divide a
    // partial region's display size by the whole-crop equivalent pixel count.
    const record = sampling(pixels, region.native_pixels);
    warnScale('IMAGE_NATIVE_UPSCALE', record, {region_index: index, native_pixels: [...region.native_pixels],
      box_fraction: [...region.box_fraction]});
    return {region_index: index, box_fraction: [...region.box_fraction], native_pixels: [...region.native_pixels],
      effective_crop_pixels: [...region.effective_crop_pixels], sampling: record};
  });
  for (const issue of quality?.issues ?? []) add('IMAGE_SOURCE_ISSUE', {
    issue: typeof issue === 'string' ? issue : {...issue},
    action: 'Resolve or explicitly review this source inspection issue; no warning count constitutes a visual pass.'});
  return {source_kind: quality?.source_kind ?? 'unknown', display_assumption: displayAssumption,
    output_sampling: outputSampling, regions, warnings, method: 'pixel-sampling-screening-not-visual-approval'};
}

/** No defaults are read from the host. Supply verified fonts and an artifact-tool slide. */
export function createReportLayout(design, {onWarning, displayPixels = DEFAULT_DISPLAY_PIXELS} = {}) {
  const d = validateDesign(design);
  requireThat(onWarning === undefined || typeof onWarning === 'function', 'onWarning must be a function.');
  positive(displayPixels?.width, 'displayPixels.width'); positive(displayPixels?.height, 'displayPixels.height');
  const display = {width: displayPixels.width, height: displayPixels.height};
  const warnings = [];
  const warn = item => { warnings.push(item); if (onWarning) onWarning(item); };

  function text(slide, {text: value, box, role = 'body', name = 'Report text', size, leading,
    fontFamily = d.font_family, fill = d.colors.ink, bold = false, align = 'left'} = {}) {
    nonempty(value, `${name} text`);
    nonempty(name, 'text name');
    requireThat(ROLES.includes(role), `unknown text role: ${role}.`);
    nonempty(fontFamily, `${name} fontFamily`);
    color(fill, `${name} fill`);
    requireThat(typeof bold === 'boolean', `${name} bold must be boolean.`);
    requireThat(['left', 'center', 'right', 'justify'].includes(align), `${name} has invalid alignment.`);
    const position = checkedBox(box, d.canvas, name);
    size ??= d.text_roles[role].size;
    leading ??= d.text_roles[role].leading;
    const estimate = estimateText(value, {width: position.width, size, leading});
    const issues = [];
    if (estimate.widthOverflow) issues.push('unbroken text may exceed available width');
    if (estimate.height > position.height + EPSILON) issues.push('estimated text height exceeds available height');
    if (issues.length) warn({code: 'TEXT_MAY_OVERFLOW', name, issues, box: [...box], estimate,
      action: 'Enlarge or rearrange the box, or split the page; render to verify. Text and font size were not changed.'});
    requireThat(typeof slide?.shapes?.add === 'function', 'slide.shapes.add is required.');
    const shape = slide.shapes.add({geometry: 'textbox', name, position, fill: 'none', line: {fill: 'none', width: 0}});
    shape.text = value;
    shape.text.style = {
      typeface: fontFamily, fontSize: size, lineSpacing: leading, bold, color: fill,
      alignment: align, verticalAlignment: 'top', autoFit: 'none',
      insets: {left: 0, right: 0, top: 0, bottom: 0},
    };
    return {shape, estimate, warnings: issues, position};
  }

  function header(slide, {chapter, topic, box, name = 'Report header'} = {}) {
    nonempty(chapter, 'chapter'); nonempty(topic, 'topic');
    const x = box?.[0] ?? d.margin, y = box?.[1] ?? d.margin;
    const width = box?.[2] ?? d.canvas.width - 2 * d.margin;
    const chapterEstimate = estimateText(chapter, {width, ...d.text_roles.chapter});
    const topicEstimate = estimateText(topic, {width, ...d.text_roles.topic});
    const innerGap = d.gap / 2;
    const height = chapterEstimate.height + innerGap + topicEstimate.height;
    const area = checkedBox(box ?? [x, y, width, height], d.canvas, name);
    requireThat(height <= area.height + EPSILON, `${name} cannot hold the estimated chapter and topic. Increase its height or split content.`);
    const chapterBox = [x, y, width, chapterEstimate.height];
    const topicBox = [x, y + chapterEstimate.height + innerGap, width, topicEstimate.height];
    const topicPrimary = d.title_hierarchy?.primary === 'topic';
    const chapterText = text(slide, {text: chapter, box: chapterBox, role: 'chapter', bold: !topicPrimary, name: `${name} chapter`});
    const topicText = text(slide, {text: topic, box: topicBox, role: 'topic', bold: topicPrimary,
      fill: topicPrimary ? d.colors.ink : d.colors.muted, name: `${name} topic`});
    return {chapter: chapterText, topic: topicText, contentTop: y + area.height + d.gap};
  }

  function image(slide, {blob, contentType, alt, source, box, quality} = {}) {
    requireThat(blob != null, 'image blob must be supplied by the caller.');
    nonempty(contentType, 'image contentType'); nonempty(alt, 'image alt');
    const position = containImageBox(source, box, d.canvas);
    const qualityEstimate = estimateImageQuality({source, position, canvas: d.canvas, contentType,
      quality, displayPixels: display, name: alt});
    requireThat(typeof slide?.images?.add === 'function', 'slide.images.add is required.');
    const object = slide.images.add({blob, contentType, alt, fit: 'contain', position});
    qualityEstimate.warnings.forEach(warn);
    return {image: object, position, quality: qualityEstimate};
  }

  function evidence(slide, {image: asset, caption, box, captionHeight, name = 'Evidence'} = {}) {
    const area = checkedBox(box, d.canvas, name);
    requireThat(asset && typeof asset === 'object', `${name} image is required.`);
    const hasCaption = caption !== undefined && caption !== '';
    if (hasCaption) nonempty(caption, `${name} caption`);
    const estimatedHeight = hasCaption ? estimateText(caption, {width: area.width, ...d.text_roles.caption}).height : 0;
    const height = hasCaption ? (captionHeight ?? estimatedHeight) : 0;
    if (hasCaption) positive(height, `${name} captionHeight`);
    const imageHeight = area.height - (hasCaption ? height + d.gap : 0);
    requireThat(imageHeight > 0, `${name} caption and gap leave no image area. Enlarge the region or split the page.`);
    const renderedImage = image(slide, {...asset, box: [area.left, area.top, area.width, imageHeight]});
    const renderedCaption = hasCaption ? text(slide, {text: caption,
      box: [area.left, area.top + imageHeight + d.gap, area.width, height], role: 'caption', name: `${name} caption`}) : null;
    return {image: renderedImage, caption: renderedCaption};
  }

  function comparison(slide, {items, box, direction = 'horizontal', weights, captionHeight, name = 'Evidence comparison'} = {}) {
    requireThat(Array.isArray(items) && items.length >= 2, `${name} needs at least two items.`);
    requireThat(['horizontal', 'vertical'].includes(direction), `${name} direction must be horizontal or vertical.`);
    const area = checkedBox(box, d.canvas, name);
    weights ??= items.map(() => 1);
    requireThat(Array.isArray(weights) && weights.length === items.length, `${name} weights must match items.`);
    weights.forEach(weight => positive(weight, `${name} weight`));
    const horizontal = direction === 'horizontal';
    const available = (horizontal ? area.width : area.height) - d.gap * (items.length - 1);
    requireThat(available > 0, `${name} gaps leave no evidence area.`);
    const total = weights.reduce((sum, weight) => sum + weight, 0);
    let cursor = horizontal ? area.left : area.top;
    const cells = items.map((item, i) => {
      requireThat(item && typeof item === 'object', `${name} item ${i + 1} must be an object.`);
      const span = available * weights[i] / total;
      const cell = horizontal ? [cursor, area.top, span, area.height] : [area.left, cursor, area.width, span];
      cursor += span + d.gap;
      return cell;
    });
    // Equal baseline for parallel explanations unless the caller deliberately
    // supplies individual heights. Image internal axes still need visual review.
    const captionEstimates = horizontal ? items.map((item, i) => item.caption
      ? estimateText(item.caption, {width: cells[i][2], ...d.text_roles.caption}).height : 0) : [];
    const sharedHeight = captionHeight ?? (horizontal && captionEstimates.some(value => value > 0)
      ? Math.max(...captionEstimates) : undefined);
    return items.map((item, i) => evidence(slide, {...item, box: cells[i],
      captionHeight: item.captionHeight ?? sharedHeight, name: `${name} ${i + 1}`}));
  }

  function cover(slide, {englishTitle, chineseTitle, publication, overrides = {}} = {}) {
    nonempty(englishTitle, 'englishTitle'); nonempty(chineseTitle, 'chineseTitle'); nonempty(publication, 'publication');
    const w = d.canvas.width, h = d.canvas.height, contentWidth = w - 2 * d.margin;
    const background = overrides.background ?? '#FFFFFF'; color(background, 'cover background');
    requireThat(slide?.background && typeof slide.background === 'object', 'slide.background is required for cover.');
    const coverSettings = key => {
      const setting = d.cover_text_roles?.[key];
      return setting ? {size: setting.size, leading: setting.leading,
        ...(setting.font_family ? {fontFamily: setting.font_family} : {})} : {};
    };
    // Explicit cover typography is independent of the body/navigation roles.
    // Existing designs without it retain their original default and overrides.
    if (d.cover_text_roles) {
      const englishSize = overrides.english?.size ?? d.cover_text_roles.english.size;
      const chineseSize = overrides.chinese?.size ?? d.cover_text_roles.chinese.size;
      positive(englishSize, 'cover English size'); positive(chineseSize, 'cover Chinese size');
      requireThat(englishSize > chineseSize, 'cover English size must be strictly greater than cover Chinese size.');
    }
    slide.background.fill = background;
    const english = text(slide, {role: 'chapter', box: [d.margin, h * 0.17, contentWidth, h * 0.27],
      fontFamily: 'Times New Roman', fill: '#000000', bold: true, align: 'center', name: 'Cover English title',
      ...coverSettings('english'), ...overrides.english, text: englishTitle});
    const chinese = text(slide, {role: 'topic', box: [d.margin, h * 0.47, contentWidth, h * 0.16],
      fontFamily: d.font_family, fill: '#000000', align: 'center', name: 'Cover Chinese title',
      ...coverSettings('chinese'), ...overrides.chinese, text: chineseTitle});
    const journal = text(slide, {role: 'body', box: [d.margin, h * 0.78, contentWidth, h * 0.12],
      fontFamily: d.font_family, fill: '#000000', align: 'right', name: 'Cover publication',
      ...coverSettings('publication'), ...overrides.publication, text: publication});
    return {english, chinese, publication: journal};
  }

  return {design: d, displayPixels: display, warnings, text, header, image, evidence, comparison, cover};
}
