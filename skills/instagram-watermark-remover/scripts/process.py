"""Offline batch entry point. Temporary output remains private until verification."""

import argparse
import json
import os
from fractions import Fraction
from pathlib import Path
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from detect import detect
from repair import Repair, blur

LOCAL = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2"]
FF = [os.environ.get("IG_FFMPEG", "ffmpeg"), "-nostdin", "-v", "error", "-xerror"]
FFPROBE = os.environ.get("IG_FFPROBE", "ffprobe")
SUPPORTED = {".mov", ".mp4", ".m4v"}


def probe(src):
    fields = "stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,start_time,nb_frames,duration,sample_rate,channels,color_range,color_primaries,color_space,color_transfer,pix_fmt:stream_side_data=rotation"
    info = sp.check_output(
        [FFPROBE, "-v", "error", *LOCAL, "-of", "json", "-show_entries", fields, str(src)]
    )
    streams = json.loads(info)["streams"]
    v = next((s for s in streams if s["codec_type"] == "video"), None)
    a = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not v:
        raise ValueError("文件中没有视频轨")
    return v, a


def rate(v):
    fps = Fraction(v["avg_frame_rate"])
    if not (1 <= fps <= 120) or abs(Fraction(v["r_frame_rate"]) - fps) > 0.001:
        raise ValueError("帧率不稳定，已跳过以避免音画不同步")
    return fps


def read_frames(src, w, h, gray=False, limit=None):
    opts = ["-vf", f"scale={w}:{h}:flags=area,format=gray"] if gray else ["-pix_fmt", "yuv420p"]
    if limit is not None:
        opts += ["-frames:v", str(limit)]
    cmd = [
        *FF,
        *LOCAL,
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-an",
        *opts,
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    size = w * h if gray else w * h * 3 // 2
    with sp.Popen(cmd, stdout=sp.PIPE) as p:
        try:
            while True:
                raw = p.stdout.read(size)
                if not raw:
                    break
                if len(raw) != size:
                    raise ValueError("帧数据不完整")
                if gray:
                    yield np.frombuffer(raw, np.uint8).reshape(h, w)
                else:
                    data = np.frombuffer(bytearray(raw), np.uint8)
                    yield data, data[: w * h].reshape(h, w), data[w * h :].reshape(2, h // 2, w // 2)
            if p.wait():
                raise ValueError("FFmpeg 解码失败")
        finally:
            if p.poll() is None:
                p.terminate()


def encode(src, dst, v, a, fps, frames, repairs):
    w, h = v["width"], v["height"]
    seconds = float(frames / fps)
    cmd = [
        *FF,
        "-n",
        "-f",
        "rawvideo",
        "-video_size",
        f"{w}x{h}",
        "-pixel_format",
        "yuv420p",
        "-framerate",
        str(fps),
    ]
    # Preserve the input matrix when trimming tagged YUV video through the raw pipe.
    if v.get("color_range") == "tv" and v.get("color_space") not in (None, "unknown"):
        cmd += ["-color_range", "tv", "-colorspace", v["color_space"]]
    cmd += ["-i", "pipe:0"]
    if a:
        cmd += ["-t", f"{seconds:.9f}", *LOCAL, "-i", str(src), "-map", "0:v:0", "-map", "1:a:0"]
        sr = int(a["sample_rate"])
        if a["codec_name"] == "aac":
            cmd += [
                "-c:a",
                "copy",
                "-bsf:a",
                f"setts=duration='min(DURATION,{round(seconds * sr)}-PTS)'",
            ]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
    else:
        sr = 30000
    for key, arg in [
        ("color_primaries", "-color_primaries"),
        ("color_space", "-colorspace"),
        ("color_transfer", "-color_trc"),
    ]:
        if v.get(key) and v[key] != "unknown":
            cmd.extend((arg, v[key]))
    cmd += [
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "14",
        "-pix_fmt",
        "yuv420p",
        "-color_range",
        "tv",
        "-movie_timescale",
        str(sr),
        "-movflags",
        "+faststart",
        str(dst),
    ]
    with sp.Popen(cmd, stdin=sp.PIPE) as proc:
        try:
            for k, (raw, Y, UV) in enumerate(read_frames(src, w, h, limit=frames)):
                for r in repairs:
                    r.apply(k, Y, UV)
                proc.stdin.write(raw)
            proc.stdin.close()
            if proc.wait():
                raise ValueError("编码失败")
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
            raise


def verify(dst, v, a, fps, frames, repairs):
    check, sound = probe(dst)
    if (
        int(check.get("nb_frames", 0)) != frames
        or rate(check) != fps
        or any(v[z] != check[z] for z in ("width", "height"))
    ):
        raise ValueError("帧数、帧率或画幅检查失败")
    if bool(sound) != bool(a):
        raise ValueError("音轨检查失败")
    if a:
        expected = min(float(a.get("duration", frames / fps)), float(frames / fps))
        if abs(float(sound["duration"]) - expected) > 0.05 or sound["channels"] != a["channels"]:
            raise ValueError("音频时长或声道检查失败")
    # Measure the remaining high-frequency glyph and text strokes after encoding.
    probes = []
    for r in repairs:
        for region in (r.core, r.line):
            f = r.white * region
            hp = f - blur(f, 1.55 * r.scale)
            kernel = hp / max(float((hp * r.delta).sum()), 1.0)
            probes.append((r, kernel, float((kernel * r.bg[0]).sum()), []))
    count = 0
    for k, (_, Y, _) in enumerate(read_frames(dst, v["width"], v["height"])):
        count += 1
        for r, kernel, bias, scores in probes:
            if r.begin <= k < r.finish:
                scores.append(float((Y[r.ys, r.xs] * kernel).sum()) - bias)
    if count != frames:
        raise ValueError("成品解码帧数不符")
    warnings = []
    for r, kernel, bias, scores in probes:
        if (
            not scores
            or np.max(abs(kernel)) == 0
            or np.percentile(abs(np.array(scores)), 98) > 0.14
            or max(map(abs, scores)) > 0.35
        ):
            warnings.append("水印区域需复查")
    if any(r.complex > max(2, (r.finish - r.begin) * 0.42) for r in repairs):
        warnings.append("画面变化大，请检查修复细节")
    return list(dict.fromkeys(warnings))


def publish(tmp, out, stem):
    # Reserve each name without checking-then-overwriting another process's file.
    for i in range(1, 10000):
        path = out / (stem + ("" if i == 1 else f"_{i}") + ".mp4")
        try:
            if os.name == "nt":
                # On Windows rename never overwrites a file and works on exFAT too.
                os.rename(tmp, path)
            else:
                os.link(tmp, path)
            return path
        except FileExistsError:
            continue
    raise ValueError("同名成品过多")


def process(src, args):
    if not src.is_file() or src.suffix.lower() not in SUPPORTED:
        raise ValueError("请指定本地 MP4、M4V 或 MOV 视频")
    v, a = probe(src)
    fps = rate(v)
    w, h = v["width"], v["height"]
    if any(s.get("rotation", 0) for s in v.get("side_data_list", [])):
        raise ValueError("视频有旋转标记，请先将方向应用到画面")
    if (
        w % 2
        or h % 2
        or w < 288
        or h < w
        or h > 3 * w
        or "10" in v.get("pix_fmt", "")
        or v.get("color_transfer") in ("smpte2084", "arib-std-b67")
    ):
        raise ValueError("当前适合常规 SDR 竖屏或方形视频，此画幅或色彩格式暂不支持")
    if abs(float(v.get("start_time", 0))) > 0.01 or (a and abs(float(a.get("start_time", 0))) > 0.01):
        raise ValueError("音视频轨有时间偏移，已跳过以避免音画不同步")
    sh = round(360 * h / w)
    expected = int(v.get("nb_frames") or round(float(v.get("duration", 0)) * float(fps)))
    if not expected:
        raise ValueError("无法确认视频时长")
    total, cut, marks = detect(read_frames(src, 360, sh, True), (sh, 360), float(fps), expected)
    if abs(total - expected) > max(2, round(float(fps) * 0.1)):
        raise ValueError("帧数与声明时长不符，请检查原片")
    if not args.only_outro and marks:
        print(
            "  检测到 "
            + "、".join(
                f"中心 ({round(w * m.cx)}, {round(w * m.cy)}) 约 {float(m.start / fps):.2f}–{float(m.stop / fps):.2f} 秒"
                for m in marks
            ),
            flush=True,
        )
    if cut < total:
        print(f"  片尾从 {float(cut / fps):.3f} 秒开始，正片 {cut} 帧", flush=True)
    else:
        print("  未确认平台片尾，保留原结尾", flush=True)
    if args.only_outro:
        marks = []
    frames = total if args.keep_outro else cut
    if not marks and frames == total:
        print("  未确认目标，跳过，不生成副本。")
        return "skipped"
    if not marks and not args.only_outro:
        print("  没有确认角标水印，仅检测到片尾。")
    if args.analyze:
        return "detected"
    repairs = [Repair(m, w, h, cut, float(fps), marks) for m in marks]
    if repairs:
        for k, (_, Y, UV) in enumerate(read_frames(src, w, h, limit=cut)):
            for r in repairs:
                r.collect(k, Y, UV)
        for r in repairs:
            r.fit()
    out = args.output.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    suffix = ("_去水印" if marks else "") + ("_去片尾" if frames < total else "")
    with tempfile.TemporaryDirectory(prefix=".ig-", dir=out) as folder:
        tmp = Path(folder) / "result.mp4"
        encode(src, tmp, v, a, fps, frames, repairs)
        warnings = verify(tmp, v, a, fps, frames, repairs)
        path = publish(tmp, out, src.stem + suffix + ("_待复查" if warnings else ""))
    sound = "保留原 AAC" if a and a["codec_name"] == "aac" else ("音频转为 AAC" if a else "原片无声")
    print(f"  已导出 {path}  {w}×{h}，{float(frames / fps):.3f} 秒，{sound}", flush=True)
    if frames < total:
        print(f"  已剪掉 Instagram 片尾 {float((total - frames) / fps):.3f} 秒", flush=True)
    elif cut < total:
        print("  已按要求保留 Instagram 片尾", flush=True)
    if warnings:
        print("  " + "，".join(warnings))
        return "review"
    return "ok"


def main():
    p = argparse.ArgumentParser(
        description="默认去除 Instagram Reels 水印并剪掉已确认的平台片尾。可输入多个文件或文件夹。"
    )
    p.add_argument("sources", type=Path, nargs="+")
    p.add_argument("-o", "--output", type=Path, default=Path.cwd() / "去水印视频" / "已去片尾")
    p.add_argument("--analyze", action="store_true", help="只检测，不写文件")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--keep-outro", action="store_true", help="去水印并保留片尾")
    mode.add_argument("--only-outro", action="store_true", help="只剪掉确认的平台片尾")
    args = p.parse_args()
    files = []
    for src in args.sources:
        src = src.expanduser().resolve()
        if src.is_dir():
            files.extend(
                sorted(
                    f.resolve()
                    for f in src.iterdir()
                    if f.is_file()
                    and f.suffix.lower() in SUPPORTED
                    and not f.name.startswith(".")
                    and "_去水印" not in f.stem
                    and "_去片尾" not in f.stem
                )
            )
        else:
            files.append(src)
    if not files:
        p.error("没有找到待处理视频")
    failed = False
    for src in dict.fromkeys(files):
        print(f"正在检查 {src.name}", flush=True)
        try:
            process(src, args)
        except (
            OSError,
            ValueError,
            sp.CalledProcessError,
            KeyError,
            ZeroDivisionError,
            OverflowError,
        ) as e:
            print(f"  处理失败，原文件未更改。{e}", file=sys.stderr, flush=True)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
