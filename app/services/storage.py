import io
import logging
import uuid
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, TypeVar
from urllib.parse import unquote, urlsplit
from fastapi import UploadFile, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageCms, ImageOps
from app.config import get_settings

settings = get_settings()
log = logging.getLogger(__name__)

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


HIGH_BIT_DEPTH_MODES = {"I", "I;16", "I;16B", "I;16L", "I;16N", "F"}
_SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def _to_8bit(img: Image.Image) -> Image.Image:
    """16-bit grayscale PNGs open as I;16 / I; convert('RGB') would clip them to white."""
    if img.mode not in HIGH_BIT_DEPTH_MODES:
        return img
    # Tone values are 0..65535 in a 16-bit PNG; scale them down to 0..255.
    return img.convert("I").point(lambda v: v * (1 / 256)).convert("L")


def _to_srgb(img: Image.Image, icc_profile: Optional[bytes], mode: str) -> Image.Image:
    """Convert to `mode` (RGB/RGBA), mapping an embedded colour profile (e.g. Display P3) to sRGB.

    The output is saved without a profile, which browsers read as sRGB; skipping this step
    would make wide-gamut photos look dull. A missing or unusable profile falls back to a
    plain mode conversion.
    """
    if icc_profile:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
            converted = ImageCms.profileToProfile(img, src, _SRGB_PROFILE, outputMode=mode)
            if converted is not None:
                return converted
        except Exception:
            log.debug("Ignoring unusable ICC profile", exc_info=True)
    return img.convert(mode)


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

    icc_profile = img.info.get("icc_profile")
    img = _to_8bit(img)
    # Any mode can carry transparency (P/L/RGB via a tRNS key), not only the alpha modes.
    has_alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
    if has_alpha:
        img = img.convert("RGBA")
    elif img.mode not in ("RGB", "L", "CMYK"):  # modes a colour profile can describe directly
        img = img.convert("RGB")
    img = _to_srgb(img, icc_profile, "RGBA" if has_alpha else "RGB")
    if has_alpha:
        flat = Image.new("RGB", img.size, (255, 255, 255))
        flat.paste(img, mask=img.getchannel("A"))
        img = flat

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


def delete_stored(urls: Iterable[str]) -> None:
    """Remove files that save_upload stored. Call it after the DB commit that drops their rows.

    Best effort: a file that is already gone, or a storage error, is logged and never fails
    the request (the rows are gone, so the worst case is an orphaned file).
    """
    bucket_paths: List[str] = []
    for url in urls:
        try:
            if url.startswith("/uploads/"):
                root = Path(settings.upload_dir).resolve()
                path = (root / url.removeprefix("/uploads/")).resolve()
                if path.is_relative_to(root):
                    path.unlink(missing_ok=True)
                continue
            marker = f"/storage/v1/object/public/{settings.supabase_bucket}/"
            url_path = urlsplit(url).path
            if marker in url_path:
                bucket_paths.append(unquote(url_path.split(marker, 1)[1]))
        except Exception:
            log.warning("Could not delete stored photo %s", url, exc_info=True)

    if bucket_paths and settings.supabase_url and settings.supabase_key:
        try:
            _supabase_client().storage.from_(settings.supabase_bucket).remove(bucket_paths)
        except Exception:
            log.warning("Could not delete stored photos %s", bucket_paths, exc_info=True)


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
