"""Find persistent Instagram glyphs and a separately verified closing card."""

from dataclasses import dataclass
import numpy as np


@dataclass
class Mark:
    cx: float
    cy: float
    size: float
    left: float
    right: float
    start: int
    stop: int


def glyph(n):
    """Analytic outline. Pixel centres lie at half coordinates."""
    y, x = (np.indices((n, n), dtype=np.float32) + 0.5) / n - 0.5
    a, b = abs(x) - 0.21, abs(y) - 0.21
    d = np.hypot(a.clip(0), b.clip(0)) + np.minimum(np.maximum(a, b), 0)
    f = np.minimum(abs(d - 0.245) - 0.045, abs(np.hypot(x, y) - 0.211) - 0.044)
    return np.clip(0.5 - n * np.minimum(f, np.hypot(x - 0.267, y + 0.267) - 0.06), 0, 1)


def template(n):
    p = glyph(n)
    p -= p.mean()
    return p / (np.linalg.norm(p) + 1e-8)


def match(p, t):
    p = p.astype(np.float32)
    p -= p.mean(axis=(-2, -1), keepdims=True)
    return np.sum(t * p, axis=(-2, -1)) / np.sqrt(np.sum(p * p, axis=(-2, -1)) + 4 * t.size)


def corr(img, n):
    """Valid normalized cross correlation, without a tensor of image windows."""
    img = img.astype(np.float32)

    def sums(a):
        s = np.pad(np.cumsum(np.cumsum(a, axis=0, dtype=np.float64), axis=1), ((1, 0), (1, 0)))
        return s[n:, n:] - s[:-n, n:] - s[n:, :-n] + s[:-n, :-n]

    var = sums(img * img) - sums(img) ** 2 / (n * n)
    ft = np.fft.rfft2(img) * np.fft.rfft2(template(n), s=img.shape, axes=(-2, -1)).conj()
    dots = np.fft.irfft2(ft, s=img.shape, axes=(-2, -1))[: var.shape[0], : var.shape[1]]
    return dots / np.sqrt(var.clip(0) + n * n * 9)


def card(frames, times, stats, fps):
    h, w = frames.shape[1:]
    pts = []
    for i in np.flatnonzero(times >= len(stats) - round(8 * fps)):
        img = frames[i]
        if stats[times[i], 0] > 115:
            continue
        roi = img[max(0, h // 2 - 66) : h // 2 + 60, w // 2 - 58 : w // 2 + 58]
        for n in (51, 47, 55):
            if min(roi.shape) < n:
                continue
            c = corr(roi, n)
            y, x = np.unravel_index(c.argmax(), c.shape)
            if c[y, x] > 0.60 and abs(x + n / 2 - 58) < 7:
                pts.append(int(times[i]))
                break
    length = len(stats)
    if len(pts) < 2 or length - pts[-1] > fps * 1.35:
        return length
    # Use the last contiguous card, even if a logo appeared in the main video.
    i = len(pts) - 1
    while i > 0 and pts[i] - pts[i - 1] <= fps * 2.8:
        i -= 1
    first = pts[i]
    if len(pts) - i < 2 or first < fps * 0.25:
        return length
    lo = max(1, first - round(fps * 0.75))
    m, dev = stats.T
    for k in range(first, lo - 1, -1):
        if m[k] < 12 and dev[k] < 6:
            while k > lo and m[k - 1] < 12 and dev[k - 1] < 6:
                k -= 1
            return k
    delta = m[lo - 1 : first] - m[lo : first + 1]
    ix = lo + int(delta.argmax())
    if delta.max() > 23 and m[ix] < m[ix - 1] * 0.68:
        return ix
    # Do not cut at a guessed boundary.
    return length


def name_bounds(stack, x, y, n):
    """Measure the variable-width, edge-aligned account line below a glyph."""
    h, w = stack.shape[1:]
    yy = round(y + 1.93 * n)
    x0 = max(0, x - 10 * n)
    x1 = min(w, x + 11 * n)
    r = max(3, round(n * 0.32))
    if yy - r < 0 or yy + r >= h:
        return None
    roi = stack[:, yy - r : yy + r + 1, x0:x1].astype(np.float32)
    # Text contains bright strokes that repeat at the same coordinates over time.
    mid = np.percentile(roi, 60, axis=0)
    high = mid - np.minimum.reduce([np.roll(mid, d, k) for d in (-2, 2) for k in (0, 1)])
    hit = np.any((mid > 176) & (high > 23), axis=0)
    idx = np.flatnonzero(hit) + x0
    if not len(idx):
        return None
    pieces = np.split(idx, np.where(np.diff(idx) > max(6, n * 0.32))[0] + 1)
    candidates = [z for z in pieces if len(z) >= 5 and z[0] < x + n + 2 and z[-1] > x - 2]
    if not candidates:
        return None
    z = max(candidates, key=len)
    return float(min(x, z[0])), float(max(x + n, z[-1] + 1))


def detect(stream, shape, fps, expected):
    """Collect a bounded sample set and frame-accurate luminance statistics."""
    stats = []
    seen = []
    ts = []
    step = max(1, round(fps / 5), round(expected / 360))
    for k, f in enumerate(stream):
        stats.append((f.mean(), f.std()))
        if k % step == 0 or (k >= expected - 9 * fps and k % max(1, round(fps / 6)) == 0):
            seen.append(f)
            ts.append(k)
    if not seen:
        raise ValueError("视频没有可解码画面")
    frames = np.stack(seen)
    times = np.array(ts)
    seen.clear()
    cut = card(frames, times, np.array(stats), fps)
    ids = np.flatnonzero(times < cut)
    if len(ids) < 2:
        return len(stats), cut, []
    h, w = shape
    # Scan both side regions. First try the native Reels scale, then alternatives.
    samples = ids[np.linspace(0, len(ids) - 1, min(len(ids), 42)).round().astype(int)]
    found = []
    for n in (19, 16, 22):
        for j in samples:
            for offset in [0, w - 108]:
                region = frames[j, :, offset : offset + 108]
                c = corr(region, n)
                y, x = np.unravel_index(c.argmax(), c.shape)
                if c[y, x] > 0.52:
                    found.append((int(x + offset), int(y), n, float(c[y, x]), j))
        if n == 19 and len(found) >= min(4, len(samples)):
            break
    groups = []
    for x, y, n, s, j in sorted(found, key=lambda z: -z[3]):
        for g in groups:
            if abs(x + n / 2 - g[0] - g[2] / 2) < 6 and abs(y + n / 2 - g[1] - g[2] / 2) < 6:
                g[3].add(j)
                break
        else:
            groups.append([x, y, n, {j}])
    marks = []
    for x, y, n, observations in groups:
        if len(observations) < 2:
            continue
        stack = frames[ids, y : y + n, x : x + n]
        scores = match(stack, template(n))
        strong = np.flatnonzero(scores > 0.48)
        if len(strong) < 2:
            continue
        name = name_bounds(frames[ids[strong]], x, y, n)
        if name is None:
            continue
        # The handle remains white during the multicolour icon animation.
        left, right = map(int, name)
        yy = round(y + 1.93 * n)
        line = frames[ids, yy - 6 : yy + 7, left:right].astype(np.float32)
        edges = np.diff(line, axis=1)
        ref = np.median(edges[strong], axis=0)
        ref -= ref.mean()
        if np.std(ref) > 13:
            sim = match(edges, ref / np.linalg.norm(ref))
            strong = np.union1d(strong, np.flatnonzero(sim > 0.66))
        spans = np.split(
            strong, np.where(np.diff(times[ids[strong]]) > max(fps * 3.25, 2.1 * step))[0] + 1
        )
        for span in spans:
            if len(span) < 2 or max(scores[span]) < 0.52:
                continue
            t0 = int(times[ids[span[0]]])
            t1 = int(times[ids[span[-1]]])
            marks.append(
                Mark(
                    (x + n / 2) / w,
                    (y + n / 2) / w,
                    n / w,
                    name[0] / w,
                    name[1] / w,
                    max(0, t0 - step),
                    min(cut, t1 + step + 1),
                )
            )
    return len(stats), cut, sorted(marks, key=lambda m: m.start)
