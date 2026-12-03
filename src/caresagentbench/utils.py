import json
import math
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from filetype import guess_extension, guess_mime
from PIL import Image as PILImage


def evenly_sample[T](items: list[T], k: int | None) -> list[T]:
    """Downsample ``items`` to ``k`` items, evenly spaced, keeping both ends."""
    # 5->2 this would select first & last
    # 5->3 this would select first, middle, last
    if k is None:
        return items

    n = len(items)
    if k >= n:
        return items
    if k == 1:
        return items[:1]
    return [items[round(i * (n - 1) / (k - 1))] for i in range(k)]


def image_size(path: Path) -> list[int]:
    """``[width, height]`` of an image file, read from its header."""
    with PILImage.open(path) as img:
        return list(img.size)


def downsample_image(path: Path | bytes, max_dim: int | None) -> bytes:
    source = path.read_bytes() if isinstance(path, Path) else path
    with PILImage.open(BytesIO(source)) as img:
        width, height = img.size

        # resize if exceeding max_dim
        needs_resize = max_dim is not None and max(width, height) > max_dim
        if img.format == "JPEG" and not needs_resize and img.mode in ("RGB", "L", "1"):
            return source

        if needs_resize:
            assert max_dim is not None
            scale = max_dim / max(width, height)
            img = img.resize(
                (max(1, round(width * scale)), max(1, round(height * scale)))
            )

        # unify formats: jpeg + rgb.
        if img.mode not in ("RGB", "L", "1"):
            img = img.convert("RGB")
        buffer = BytesIO()
        img.save(buffer, format="JPEG", quality=90)
        return buffer.getvalue()


def get_video_frame(
    path: Path | bytes, max_dim: int | None, framesec: float | None = None, fps: int = 2
) -> list[bytes]:
    if framesec is not None and framesec < 0:
        raise ValueError("framesec must not be negative")
    if framesec is None and fps <= 0:
        raise ValueError("fps must be greater than zero")

    with TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        if isinstance(path, Path):
            video_path = path
        else:
            extension = guess_extension(path) or "bin"
            video_path = temp_path / f"input.{extension}"
            video_path.write_bytes(path)

        output_pattern = temp_path / "frame-%08d.jpg"
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
        ]
        if framesec is not None:
            command.extend(["-ss", str(framesec), "-frames:v", "1"])
        else:
            command.extend(["-vf", f"fps={fps}"])
        command.extend(["-q:v", "2", str(output_pattern)])

        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            message = result.stderr.decode(errors="replace").strip()
            raise ValueError(f"Unable to decode video: {message}")

        frames = [
            downsample_image(frame_path, max_dim)
            for frame_path in sorted(temp_path.glob("frame-*.jpg"))
        ]
        if framesec is not None and not frames:
            raise ValueError(f"Unable to decode video frame at {framesec} seconds")
        return frames


def get_video_length(path: Path | bytes) -> float:
    """Return a video's duration in seconds, as reported by ffprobe."""
    with TemporaryDirectory() as temp_dir:
        if isinstance(path, Path):
            video_path = path
        else:
            extension = guess_extension(path) or "bin"
            video_path = Path(temp_dir) / f"input.{extension}"
            video_path.write_bytes(path)

        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,duration",
                "-of",
                "json",
                str(video_path),
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode:
            message = result.stderr.decode(errors="replace").strip()
            raise ValueError(f"Unable to determine video duration: {message}")

        try:
            metadata = json.loads(result.stdout)
            format_metadata = metadata.get("format", {})
            candidates = [format_metadata.get("duration")]
            candidates.extend(
                stream.get("duration")
                for stream in metadata.get("streams", [])
                if stream.get("codec_type") == "video"
            )
        except (AttributeError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Unable to determine video duration") from exc

        duration = None
        for candidate in candidates:
            try:
                value = float(candidate)
            except (TypeError, ValueError):
                continue
            if math.isfinite(value) and value >= 0:
                duration = value
                break
        if duration is None:
            raise ValueError("Unable to determine video duration")
        return duration


def get_image(
    path: Path | bytes,
    max_dim: int | None,
    fps: int | None = None,
    framesec: float | None = None,
) -> bytes | list[bytes]:
    mime_type = guess_mime(path)
    if mime_type is not None and mime_type.startswith("image/"):
        return downsample_image(path, max_dim)
    if mime_type is not None and mime_type.startswith("video/"):
        if fps is None and framesec is None:
            raise ValueError(
                "Either fps or framesec must be provided for video artifacts."
            )

        # if framesec is provided, we only need the first frame, i.e.
        frames = get_video_frame(
            path,
            max_dim,
            framesec=framesec,
            fps=2 if fps is None else fps,
        )
        if framesec is not None:
            return frames[0]
        return frames
    raise ValueError(f"Unsupported mime type: {mime_type}")
