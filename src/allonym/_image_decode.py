"""Private, resource-bounded subprocess for normalizing an image snapshot."""

from __future__ import annotations

import io
import sys
import warnings


def _deny_network(event: str, _args: tuple[object, ...]) -> None:
    if event.startswith("socket."):
        raise RuntimeError("Network unavailable in the image decoder.")


def normalize(data: bytes, fmt: str, size: tuple[int, int]) -> bytes:
    from PIL import Image, ImageFile, ImageOps

    ImageFile.LOAD_TRUNCATED_IMAGES = False
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with Image.open(io.BytesIO(data), formats=[fmt]) as image:
            if (
                image.format != fmt
                or image.size != size
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError("Unexpected image type or dimensions.")
            image.verify()

        with Image.open(io.BytesIO(data), formats=[fmt]) as image:
            image.load()
            orientation = image.getexif().get(274, 1)
            if type(orientation) is not int or orientation not in range(1, 9):
                raise ValueError("Invalid image orientation.")
            oriented = ImageOps.exif_transpose(image).convert("RGBA")
            clean = Image.new("RGB", oriented.size, "white")
            clean.paste(oriented, mask=oriented.getchannel("A"))
            result = io.BytesIO()
            clean.save(result, format="PNG")
            return result.getvalue()


def main() -> int:
    sys.addaudithook(_deny_network)
    try:
        fmt, width, height = sys.argv[1:]
        data = sys.stdin.buffer.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            return 3
        sys.stdout.buffer.write(normalize(data, fmt, (int(width), int(height))))
    except Exception:
        # Worker diagnostics may contain local paths or content. Do not relay them.
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
