import io
import uuid
from pathlib import Path
from typing import List, Optional, Sequence, TypeVar
from fastapi import UploadFile, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps
from app.config import get_settings

settings = get_settings()

ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SIZE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 60_000_000  # refuse absurd dimensions before decoding (memory)
MAX_SIDE_PX = 1600
WEBP_QUALITY = 80
MAX_PHOTOS = 6
MAX_PHOTOS_DETAIL = f"Najviše {MAX_PHOTOS} fotografija"

INVALID_IMAGE_DETAIL = "Samo JPEG, PNG ili WebP slike su dozvoljene"


def _supabase_client():
    from supabase import create_client
    return create_client(settings.supabase_url, settings.supabase_key)


def _process_image(contents: bytes) -> bytes:
    """Validate the bytes as a real image and re-encode them as a clean, bounded WebP.

    Re-encoding from pixels drops all metadata (EXIF incl. GPS, XMP, ICC, comments).
    """
    try:
        img = Image.open(io.BytesIO(contents))
        if img.format not in ALLOWED_FORMATS:
            raise ValueError("unsupported format")
        if img.width * img.height > MAX_PIXELS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Slika ima prevelike dimenzije")
        # JPEG only: let the decoder downscale by 1/2..1/8 while keeping both sides >= the target.
        img.draft("RGB", (MAX_SIDE_PX, MAX_SIDE_PX))
        img.load()
        img = ImageOps.exif_transpose(img)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_IMAGE_DETAIL)

    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, (255, 255, 255))
        img.paste(rgba, mask=rgba.getchannel("A"))
    else:
        img = img.convert("RGB")

    img.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX), Image.Resampling.LANCZOS)  # never upscales
    img.info = {}

    out = io.BytesIO()
    img.save(out, format="WEBP", quality=WEBP_QUALITY)
    return out.getvalue()


async def save_upload(file: UploadFile, subdir: str) -> str:
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_IMAGE_DETAIL)

    contents = await file.read()
    if len(contents) > MAX_SIZE_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Slika je prevelika (max 8MB)")

    contents = await run_in_threadpool(_process_image, contents)
    filename = f"{uuid.uuid4().hex}.webp"

    if settings.supabase_url and settings.supabase_key:
        client = _supabase_client()
        path = f"{subdir}/{filename}"
        client.storage.from_(settings.supabase_bucket).upload(
            path,
            contents,
            {"content-type": "image/webp"},
        )
        public_url = client.storage.from_(settings.supabase_bucket).get_public_url(path)
        return public_url

    # Local fallback
    base_dir = Path(settings.upload_dir) / subdir
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / filename).write_bytes(contents)
    return f"/uploads/{subdir}/{filename}"


def ensure_photo_capacity(current_count: int) -> None:
    if current_count >= MAX_PHOTOS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=MAX_PHOTOS_DETAIL)


P = TypeVar("P")


def reorder_photos(photos: Sequence[P], first: Optional[P] = None) -> List[P]:
    """Renumber sort_order to 0..n-1 keeping the given order; `first` (if any) moves to the front."""
    ordered = list(photos)
    if first is not None:
        ordered = [first] + [p for p in ordered if p is not first]
    for i, p in enumerate(ordered):
        p.sort_order = i  # type: ignore[attr-defined]
    return ordered
