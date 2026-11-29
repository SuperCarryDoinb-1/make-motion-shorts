"""Check a rendered cut and optionally assemble a phone-size JPEG contact sheet."""
import argparse
import json
import math
import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path


def run(*args, data=None):
    result = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip() or "媒体处理失败")
    return result.stdout


def sheet(ffmpeg, video, dest, times, portrait):
    if dest.suffix.lower() not in (".jpg", ".jpeg"):
        raise ValueError("审片图请使用 .jpg 或 .jpeg")
    if dest.exists():
        raise ValueError(f"审片图已存在，请换一个文件名：{dest}")
    w, h = (216, 384) if portrait else (320, 180)
    scale = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
             f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    frames = bytearray()
    for t in times:
        frame = run(ffmpeg, "-v", "error", "-ss", str(t), "-i", video, "-map", "0:v:0",
                    "-vf", scale, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
        if len(frame) != w * h * 3:
            raise ValueError(f"{t} 秒处没有取得完整画面")
        frames.extend(frame)
    columns = min(4, math.ceil(math.sqrt(len(times))))
    rows = math.ceil(len(times) / columns)
    jpg = run(ffmpeg, "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
              "-video_size", f"{w}x{h}", "-i", "-", "-vf", f"tile={columns}x{rows}",
              "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "-", data=frames)
    if not jpg.startswith(b"\xff\xd8"):
        raise ValueError("未生成完整的 JPEG 审片图")
    with dest.open("xb") as output:
        output.write(jpg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--size", help="例如 1080x1920")
    parser.add_argument("--fps", type=Fraction)
    parser.add_argument("--duration", type=float, help="秒，允许一帧误差")
    parser.add_argument("--audio", choices=["present", "none"])
    parser.add_argument("--at", help="从左到右、从上到下的取帧秒数，用半角逗号分隔")
    parser.add_argument("--sheet", type=Path, help="新建的 JPEG 路径；父目录需存在")
    args = parser.parse_args()
    ffmpeg = os.environ.get("FFMPEG") or "ffmpeg"
    ffprobe = os.environ.get("FFPROBE") or "ffprobe"
    video = args.video.resolve(strict=True)
    info = json.loads(run(ffprobe, "-v", "error", "-show_streams", "-show_format",
                          "-of", "json", video))
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise ValueError("输入没有视频流")
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    fps = Fraction(v["avg_frame_rate"])
    seconds = float(v.get("duration") or info["format"]["duration"])
    size = f"{v['width']}x{v['height']}"
    if args.at and not args.sheet:
        parser.error("--at 需要同时指定 --sheet")
    run(ffmpeg, "-v", "error", "-xerror", "-i", video, "-map", "0:v:0",
        "-map", "0:a:0?", "-f", "null", "-")
    report = dict(size=size, fps=str(fps), video_seconds=seconds, frames=v.get("nb_frames"),
                  video=v["codec_name"], audio=audio and audio["codec_name"],
                  audio_seconds=audio and audio.get("duration"), decode="ok")
    errors = []
    if args.size and size != args.size.lower():
        errors.append(f"尺寸与 {args.size} 不符")
    if args.fps and args.fps != fps:
        errors.append(f"平均帧率与 {args.fps} 不符")
    if args.duration is not None and abs(seconds - args.duration) > 1 / float(fps) + 1e-6:
        errors.append(f"时长与 {args.duration} 秒相差超过一帧")
    if args.audio and (args.audio == "present") != bool(audio):
        errors.append("音轨有无不符合要求")
    if args.sheet:
        times = ([float(t) for t in args.at.split(",")] if args.at else
                 [round(seconds * part, 4) for part in (.02, .20, .48, .72, .94)])
        if not times or len(times) > 24 or any(not 0 <= t < seconds for t in times):
            raise ValueError("审片图支持 1–24 个时间点，均须在成片内")
        sheet(ffmpeg, video, args.sheet, times, v["height"] > v["width"])
        report.update(sheet=str(args.sheet), times=times)
    print(json.dumps({**report, "mismatches": errors}, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, ZeroDivisionError) as err:
        sys.exit(str(err))
