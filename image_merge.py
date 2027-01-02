"""将多张图片纵向合并为一张长图。"""

import io

try:
    from PIL import Image
    _RESAMPLE = getattr(getattr(Image, 'Resampling', Image), 'LANCZOS')
except Exception:
    Image = None
    _RESAMPLE = None


def _to_rgb(image):
    if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
        rgba = image.convert('RGBA')
        background = Image.new('RGB', rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return image.convert('RGB')


def merge_images(images, *, width=1080, max_height=12000, max_bytes=9 * 1024 * 1024):
    if Image is None or not isinstance(images, (list, tuple)) or len(images) < 2:
        return None
    opened = []
    try:
        for data in images:
            if not isinstance(data, (bytes, bytearray)) or not data:
                continue
            image = Image.open(io.BytesIO(data))
            image.load()
            opened.append(_to_rgb(image))
            image.close()
        if len(opened) < 2:
            return None

        max_width = max(image.width for image in opened)
        target_width = min(max_width, int(width)) if width and int(width) > 0 else max_width
        target_width = max(1, target_width)

        def sizes_for(current_width):
            result = []
            for image in opened:
                height = max(1, round(image.height * current_width / image.width))
                result.append((current_width, height))
            return result

        sizes = sizes_for(target_width)
        total_height = sum(height for _, height in sizes)
        if max_height and int(max_height) > 0 and total_height > int(max_height):
            factor = int(max_height) / total_height
            target_width = max(1, int(target_width * factor))
            sizes = sizes_for(target_width)
            total_height = sum(height for _, height in sizes)

        canvas = Image.new('RGB', (target_width, total_height), (255, 255, 255))
        offset = 0
        for image, (new_width, new_height) in zip(opened, sizes):
            if image.size != (new_width, new_height):
                image = image.resize((new_width, new_height), _RESAMPLE)
            canvas.paste(image, (0, offset))
            offset += new_height

        max_bytes = max(1, int(max_bytes))
        quality = 90
        current = canvas
        data = b''
        for _ in range(8):
            buffer = io.BytesIO()
            current.save(buffer, format='JPEG', quality=quality, optimize=True)
            data = buffer.getvalue()
            if len(data) <= max_bytes:
                return data
            if quality > 60:
                quality -= 10
            else:
                current = current.resize(
                    (max(1, int(current.width * 0.8)), max(1, int(current.height * 0.8))),
                    _RESAMPLE,
                )
        return data
    except Exception:
        return None
    finally:
        for image in opened:
            try:
                image.close()
            except Exception:
                pass
