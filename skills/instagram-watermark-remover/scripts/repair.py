"""Local restoration in native limited-range YUV. No model files required."""

import numpy as np
from detect import template, match, glyph


def ramp(v):
    a = np.clip(v, 0, 1)
    return a * a * (3 - 2 * a)


def blur(im, sigma):
    r = max(1, round(2.8 * sigma))
    kernel = np.exp(-0.5 * (np.arange(-r, r + 1, dtype=np.float32) / sigma) ** 2)
    kernel /= kernel.sum()
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r, r)
        window = np.lib.stride_tricks.sliding_window_view(
            np.pad(im, pad, mode="edge"), 2 * r + 1, axis=axis
        )
        im = np.einsum("ijk,k->ij", window, kernel)
    return im


def half(x):
    h, w = x.shape
    return x.reshape(h // 2, 2, w // 2, 2).mean((1, 3))


def blend(data, patch, mask):
    return np.rint(data + (patch - data) * mask).clip(0, 255).astype(np.uint8)


def solve(obs, trust, scale):
    """Weighted biharmonic interpolation across opaque strokes, with a soft data term."""
    t = trust.astype(np.float32)
    q = obs.astype(np.float32)
    z = blur(q * t, 2.2 * scale) / np.maximum(blur(t, 2.2 * scale), 1e-5)
    z = q * t + z * (1 - t)
    wt = (3.3 * t * t + 4.2 * t**10) / max(0.7, scale**2)
    wt[0:2, :] = wt[-2:, :] = wt[:, 0:2] = wt[:, -2:] = 1200
    a = wt[2:-2, 2:-2]
    b = (q * wt)[2:-2, 2:-2]
    lap = 0.11
    norm = 1 / (20 + 4 * lap + a)
    for _ in range(min(120, round(33 * scale**2 + 10))):
        axis = z[2:-2, 1:-3] + z[2:-2, 3:-1] + z[1:-3, 2:-2] + z[3:-1, 2:-2]
        diag = z[1:-3, 1:-3] + z[1:-3, 3:-1] + z[3:-1, 1:-3] + z[3:-1, 3:-1]
        far = z[2:-2, :-4] + z[2:-2, 4:] + z[:-4, 2:-2] + z[4:, 2:-2]
        center = z[2:-2, 2:-2]
        center += 0.59 * ((b + (8 + lap) * axis - 2 * diag - far) * norm - center)
    return z.clip(16, 235)


class Repair:
    def __init__(self, m, w, h, count, fps, other):
        self.m = m
        self.n = n = round(m.size * w)
        self.scale = n / 38
        cx, cy = round(m.cx * w), round(m.cy * w)
        self.x = max(0, int(min(m.left * w, cx - n * 0.5) - n * 0.63) // 2 * 2)
        self.y = max(0, int(cy - n * 1.15) // 2 * 2)
        self.endx = min(w, int(max(m.right * w, cx + n * 0.5) + n * 0.65) // 2 * 2)
        self.endy = min(h, int(cy + n * 2.44) // 2 * 2)
        self.ys = slice(self.y, self.endy)
        self.xs = slice(self.x, self.endx)
        self.uvs = (slice(None), slice(self.y // 2, self.endy // 2), slice(self.x // 2, self.endx // 2))
        cx -= self.x
        cy -= self.y
        self.icon = (slice(cy - n // 2, cy - n // 2 + n), slice(cx - n // 2, cx - n // 2 + n))
        self.t = template(n)
        y, x = np.mgrid[: self.endy - self.y, : self.endx - self.x].astype(np.float32)
        y += 0.5
        x += 0.5

        def box(left, top, right, bottom, feather):
            dx = np.maximum(np.maximum(left - x, x - right), 0)
            dy = np.maximum(np.maximum(top - y, y - bottom), 0)
            return ramp(1 - np.hypot(dx, dy) / (n * feather))

        left, right = m.left * w - self.x, m.right * w - self.x
        self.top = box(cx - 0.63 * n, cy - 0.63 * n, cx + 0.63 * n, cy + 0.63 * n, 0.26)
        self.name = box(left - 0.14 * n, cy + 1.06 * n, right + 0.14 * n, cy + 1.81 * n, 0.24)
        self.mask = np.maximum(self.top, self.name)
        self.ring = (self.mask < 0.1) & (x > 3) & (y > 3) & (x < x.max() - 3) & (y < y.max() - 3)
        self.core = box(cx - 0.52 * n, cy - 0.52 * n, cx + 0.52 * n, cy + 0.52 * n, 0.07)
        self.line = box(left - 0.08 * n, cy + 1.13 * n, right + 0.08 * n, cy + 1.72 * n, 0.08)
        self.probe = np.zeros_like(x)
        self.probe[self.icon] = glyph(n)
        self.count = count
        # Learn only from frames known to be free of this glyph.
        valid = np.ones(count, dtype=bool)
        for q in other:
            if abs(q.cx - m.cx) < 0.04 and abs(q.cy - m.cy) < 0.04:
                valid[max(0, q.start - round(0.12 * fps)) : q.stop + round(0.12 * fps)] = False
        before = np.flatnonzero(valid)
        self.off = set(
            before[np.linspace(0, len(before) - 1, min(len(before), 49)).round().astype(int)]
        )
        self.on = set(np.linspace(m.start, m.stop - 1, min(85, m.stop - m.start)).round().astype(int))
        # Short clips sometimes have just a few unmarked opening frames.
        self.opening = set(range(min(count, max(2, round(fps * 0.11))))) if not self.off else set()
        self.background = []
        self.stamped = []
        self.pad = max(1, round(0.10 * fps))
        self.scores = np.zeros(count)
        self.motion = 0
        self.complex = 0

    def collect(self, k, Y, UV):
        img = Y[self.ys, self.xs]
        self.scores[k] = match(img[self.icon], self.t)
        is_on = k in self.on and self.scores[k] > 0.43
        if k not in self.off and not is_on and not (k in self.opening and abs(self.scores[k]) < 0.16):
            return
        small = UV[self.uvs].repeat(2, 1).repeat(2, 2)
        ar = np.concatenate((img[None], small), axis=0)
        (self.stamped if is_on else self.background).append(ar)

    def fit(self):
        if not self.stamped:
            raise ValueError("原尺寸无法确认水印，已跳过")
        if not self.background:
            raise ValueError("找不到干净的参考帧，已跳过")
        self.bg = np.median(np.stack(self.background), 0).astype(np.float32)
        ink = np.median(np.stack(self.stamped), 0).astype(np.float32)
        self.background.clear()
        self.stamped.clear()
        diff = ink - self.bg
        self.bg += np.median(diff[:, self.ring], 1)[:, None, None]
        y0 = self.bg[0]
        delta = ink[0] - y0
        # A dark shadow is composited first, then the white opaque strokes.
        seed = np.clip(delta / np.maximum(234.5 - y0, 10), 0, 1) * np.maximum(self.line, self.core)
        seed[seed < 0.045] = 0
        seed = np.where(self.core > 0.1, np.where(blur(self.probe, self.scale) > 0.012, seed, 0), seed)
        sh = 0.15 * blur(seed, 6 * self.scale)
        self.white = np.clip(
            (delta + sh * (y0 - 16)) / np.maximum(234.5 - y0 + sh * (y0 - 16), 10), 0, 1
        ) * (seed > 0.001)
        self.shadow = sh
        self.delta = delta
        self.alpha = 1 - (1 - self.white) * (1 - sh)
        if self.opening and np.mean(self.white[self.probe > 0.85]) < 0.52:
            raise ValueError("开头缺少可用的无水印参考帧")
        self.stroke = self.white > 0.87
        self.sample = (self.white < 0.05).astype(np.float32)
        self.weight = np.maximum(0.02, blur(self.sample, 4 * self.scale))
        self.static_ref = np.mean(self.stroke) > 0.001
        # Refine the coarse scan to include the logo's animated entrance and exit.
        a, b = self.m.start, self.m.stop
        ids = np.flatnonzero(self.scores[a:b] > 0.42) + a
        if not len(ids):
            raise ValueError("没有稳定水印，已跳过")
        self.begin = max(0, min(a, ids[0] - 2 * self.pad))
        self.finish = min(self.count, max(b, ids[-1] + self.pad + 1))
        self.m.start = int(self.begin)
        self.m.stop = int(self.finish)

    def apply(self, k, Y, UV):
        if not self.begin <= k < self.finish:
            return
        area = Y[self.ys, self.xs]
        obs = area.astype(np.float32)
        chrom = UV[self.uvs].astype(np.float32)
        bg = self.bg[0]
        delta = (obs - bg)[self.ring]
        stable = delta[abs(delta) < 15]
        shift = np.median(stable) if len(stable) > 0.14 * len(delta) else np.median(delta)
        base = bg + shift
        residual = obs - base
        mask = self.mask
        colored = self.scores[k] < 0.36 and np.max(abs(chrom - 128) * half(self.top)) > 36
        strength = 1.0
        test = (mask > 0.08) & (self.line < 0.02) & (self.core < 0.02)
        motion = bool((abs(residual[test]) > 14).sum() > max(3, round(5 * self.scale**2)))
        if motion and self.static_ref:
            local = blur(obs * self.sample, 4 * self.scale) / self.weight
            ok = self.stroke & (local < 182)
            if ok.sum() > 20:
                strength = float(
                    np.clip(np.median(((obs - local) / np.maximum(234.5 - local, 10))[ok]), 0, 1)
                )
            if strength > 0.93:
                strength = 1.0
            if strength < 0.04 and self.scores[k] < 0.20 and not colored:
                return
            if self.scores[k] < 0.05 and k < self.begin + 2 * self.pad and not colored:
                return
        err = residual + (bg - 16) * self.shadow * strength
        reference = self.bg[1:, ::2, ::2]
        uv = reference + np.median((chrom - reference)[:, self.ring[::2, ::2]], 1)[:, None, None]
        if not motion:
            patch = base
        else:
            self.motion += 1
            if abs(shift) > 25 or np.median(abs(err[self.ring])) > 14:
                self.complex += 1
            trans = 1 - strength * self.alpha
            # Use per-pixel transparency where possible, interpolate only opaque areas.
            clean = bg + (obs - bg - strength * self.delta) / np.maximum(0.13, trans)
            clean = np.where(mask < 0.08, obs, clean).clip(16, 235)
            trust = ramp((trans - 0.15) / 0.72)
            if colored:
                # Use the contour of the icon for the colour-changing frames.
                omit = blur(self.probe, 1.4 * self.scale) > 0.015
                clean = np.where(self.top > 0, obs, clean)
                trust[omit] = 0
            patch = solve(clean, trust, self.scale)
            move = ramp((blur(abs(patch - base), 2.5 * self.scale) - 4) / 14)
            if abs(shift) > 25:
                move = np.ones_like(move)
            patch = base + (patch - base) * (0.2 + 0.8 * move)
            cover = half(1 - trans)
            if colored:
                cover = np.maximum(cover, half(omit.astype(np.float32)))
            hue = (128 + (chrom - 128) / np.maximum(0.45, 1 - cover)).clip(16, 240)
            uvmotion = half(move)
            for j in (0, 1):
                recon = solve(hue[j], ramp((0.48 - cover) / 0.4), max(0.7, self.scale / 2))
                uv[j] += (recon - uv[j]) * uvmotion
        area[:] = blend(obs, patch, mask)
        UV[self.uvs] = blend(chrom, uv, half(mask))
