from datetime import datetime, timedelta
from math import cos, radians
from typing import Annotated, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
from app.models.pet import Species
from app.models.urgent import UrgentRequest, UrgentType, UrgentStatus
from app.models.photo import UrgentRequestPhoto
from app.models.match import MatchSuggestion, MatchStatus
from app.schemas.urgent import (
    UrgentRequestCreate, UrgentRequestUpdate, UrgentRequestResponse, UrgentRequestPhotoResponse,
)
from app.schemas.match import MatchSuggestionResponse
from app.dependencies import get_current_user, get_current_user_optional
from app.services.storage import save_upload, delete_stored, ensure_photo_capacity, reorder_photos
from app.services.matching import notify_donors_of_request
from app.config import get_settings

router = APIRouter(prefix="/api/urgent", tags=["urgent"])
settings = get_settings()

COORD_DECIMALS = 3  # ~100 m; the DB keeps exact values
# Widen bounding boxes by this much so a box on exact values never drops a row whose
# rounded position is inside the radius (rounding moves a point by at most half of this).
COORD_SLACK_DEG = 10 ** -COORD_DECIMALS
MIN_RADIUS_M = 500


def _approx(value: float) -> float:
    return round(value, COORD_DECIMALS)


def _public_distance_m(lat: float, lng: float, req: UrgentRequest) -> float:
    """Distance to the request's *public* (rounded) position.

    Anything exposed to other people (radius filter, match list, score) must be derived from
    the rounded position, or repeated queries could pin down the exact location.
    """
    return _haversine_m(lat, lng, _approx(req.lat), _approx(req.lng))


def _bounding_box(lat: float, lng: float, radius_m: float):
    deg_lat = radius_m / 111_320.0 + COORD_SLACK_DEG
    deg_lng = radius_m / (111_320.0 * max(cos(radians(lat)), 0.01)) + COORD_SLACK_DEG
    return (
        UrgentRequest.lat.isnot(None),
        UrgentRequest.lng.isnot(None),
        UrgentRequest.lat >= lat - deg_lat,
        UrgentRequest.lat <= lat + deg_lat,
        UrgentRequest.lng >= lng - deg_lng,
        UrgentRequest.lng <= lng + deg_lng,
    )


def _public_view(req: UrgentRequest, viewer: Optional[User]) -> UrgentRequestResponse:
    """What other people see: approximate location; phone/email only for logged-in viewers."""
    out = UrgentRequestResponse.model_validate(req)
    if out.lat is not None:
        out.lat = _approx(out.lat)
    if out.lng is not None:
        out.lng = _approx(out.lng)
    if viewer is None:
        out.contact_phone = None
        if out.author is not None:
            out.author = out.author.without_contact()
    return out


def _get_own_request(request_id: str, user: User, db: Session) -> UrgentRequest:
    req = db.query(UrgentRequest).filter(UrgentRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    if req.author_id != user.id and user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")
    return req


def _photo_count(request_id: str, db: Session) -> int:
    return db.query(UrgentRequestPhoto).filter(UrgentRequestPhoto.request_id == request_id).count()


def _ordered_photos(request_id: str, db: Session) -> List[UrgentRequestPhoto]:
    return (
        db.query(UrgentRequestPhoto)
        .filter(UrgentRequestPhoto.request_id == request_id)
        .order_by(UrgentRequestPhoto.sort_order, UrgentRequestPhoto.created_at)
        .all()
    )


@router.get("", response_model=List[UrgentRequestResponse])
def list_urgent(
    db: Annotated[Session, Depends(get_db)],
    viewer: Annotated[Optional[User], Depends(get_current_user_optional)],
    type_filter: Optional[UrgentType] = Query(None, alias="type"),
    species: Optional[Species] = None,
    city: Optional[str] = None,
    status_filter: Optional[UrgentStatus] = Query(None, alias="status"),
    near_lat: Optional[float] = None,
    near_lng: Optional[float] = None,
    radius_m: Optional[int] = Query(None, ge=MIN_RADIUS_M, le=50000),
    since_days: Optional[int] = Query(None, ge=1, le=365),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    q = db.query(UrgentRequest)
    if type_filter:
        q = q.filter(UrgentRequest.type == type_filter)
    if species:
        q = q.filter(UrgentRequest.species == species)
    city = (city or "").strip()
    if city:
        # See list_adoptions: lowered on both sides in the database.
        q = q.filter(func.lower(UrgentRequest.city) == func.lower(city))
    if status_filter:
        q = q.filter(UrgentRequest.status == status_filter)
    else:
        q = q.filter(UrgentRequest.status == UrgentStatus.OPEN)

    if since_days is not None:
        cutoff = datetime.utcnow() - timedelta(days=since_days)
        q = q.filter(UrgentRequest.created_at >= cutoff)

    if near_lat is not None and near_lng is not None and radius_m is not None:
        # Bounding-box prefilter (cheap, index-friendly), then in-Python Haversine on the
        # public (rounded) position. Works on SQLite + Postgres without extensions.
        q = q.filter(*_bounding_box(near_lat, near_lng, radius_m))
        rows = q.order_by(UrgentRequest.created_at.desc()).all()
        items = [r for r in rows if _public_distance_m(near_lat, near_lng, r) <= radius_m]
        items = items[offset: offset + limit]
    else:
        items = q.order_by(UrgentRequest.created_at.desc()).offset(offset).limit(limit).all()

    for r in items:
        r.author = db.query(User).filter(User.id == r.author_id).first()
    return [_public_view(r, viewer) for r in items]


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    from math import asin, sin, sqrt
    r_lat1, r_lat2 = radians(lat1), radians(lat2)
    d_lat = radians(lat2 - lat1)
    d_lng = radians(lng2 - lng1)
    a = sin(d_lat / 2) ** 2 + cos(r_lat1) * cos(r_lat2) * sin(d_lng / 2) ** 2
    return 2 * 6_371_000 * asin(sqrt(a))


@router.post("", response_model=UrgentRequestResponse, status_code=status.HTTP_201_CREATED)
def create_urgent(
    data: UrgentRequestCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    req = UrgentRequest(author_id=current_user.id, **data.model_dump())
    db.add(req)
    db.commit()
    db.refresh(req)

    # Fire-and-log: notify matching donors when a blood request is created.
    if req.type == UrgentType.BLOOD:
        try:
            notify_donors_of_request(req, db, settings.frontend_url)
        except Exception:
            pass

    req.author = current_user
    return req


@router.get("/mine", response_model=List[UrgentRequestResponse])
def list_my_urgent(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    """The caller's own requests in any status, newest first (exact data, it's their own)."""
    items = (
        db.query(UrgentRequest)
        .filter(UrgentRequest.author_id == current_user.id)
        .order_by(UrgentRequest.created_at.desc())
        .all()
    )
    for r in items:
        r.author = current_user
    return items


@router.get("/{request_id}", response_model=UrgentRequestResponse)
def get_urgent(
    request_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: Annotated[Optional[User], Depends(get_current_user_optional)],
):
    req = db.query(UrgentRequest).filter(UrgentRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    req.author = db.query(User).filter(User.id == req.author_id).first()
    return _public_view(req, viewer)


@router.put("/{request_id}", response_model=UrgentRequestResponse)
def update_urgent(
    request_id: str,
    data: UrgentRequestUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    req = db.query(UrgentRequest).filter(UrgentRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    if req.author_id != current_user.id and current_user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(req, field, value)
    db.commit()
    db.refresh(req)
    return req


@router.delete("/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_urgent(
    request_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    req = db.query(UrgentRequest).filter(UrgentRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    if req.author_id != current_user.id and current_user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")
    urls = [p.url for p in req.photos]
    db.delete(req)
    db.commit()
    delete_stored(urls)


@router.post("/{request_id}/photos", response_model=UrgentRequestPhotoResponse, status_code=status.HTTP_201_CREATED)
async def upload_urgent_photo(
    request_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = _get_own_request(request_id, current_user, db)
    ensure_photo_capacity(_photo_count(req.id, db))  # fail fast, before processing the image

    url = await save_upload(file, subdir=f"urgent/{req.id}")
    try:
        # Other uploads to this request may have landed during the await: lock the request
        # row (serializes uploads per request on Postgres; SQLite ignores it) and check again.
        db.query(UrgentRequest).filter(UrgentRequest.id == req.id).with_for_update().one()
        ensure_photo_capacity(_photo_count(req.id, db))
        last = (
            db.query(func.max(UrgentRequestPhoto.sort_order))
            .filter(UrgentRequestPhoto.request_id == req.id)
            .scalar()
        )
        photo = UrgentRequestPhoto(request_id=req.id, url=url, sort_order=0 if last is None else last + 1)
        db.add(photo)
        db.commit()
    except BaseException:
        db.rollback()
        delete_stored([url])
        raise
    db.refresh(photo)
    return photo


@router.delete("/{request_id}/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_urgent_photo(
    request_id: str,
    photo_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    _get_own_request(request_id, current_user, db)
    photo = (
        db.query(UrgentRequestPhoto)
        .filter(UrgentRequestPhoto.id == photo_id, UrgentRequestPhoto.request_id == request_id)
        .first()
    )
    if not photo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fotografija nije pronađena")
    url = photo.url
    db.delete(photo)
    db.flush()
    reorder_photos(_ordered_photos(request_id, db))
    db.commit()
    delete_stored([url])


@router.post("/{request_id}/photos/{photo_id}/cover", response_model=List[UrgentRequestPhotoResponse])
def set_urgent_cover_photo(
    request_id: str,
    photo_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    _get_own_request(request_id, current_user, db)
    photos = _ordered_photos(request_id, db)
    cover = next((p for p in photos if p.id == photo_id), None)
    if cover is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fotografija nije pronađena")
    ordered = reorder_photos(photos, first=cover)
    db.commit()
    return ordered


# ===================== Lost ↔ Found matching =====================

MATCH_RADIUS_M = 5000
MATCH_WINDOW_DAYS = 14
MATCH_TOP_N = 5


def _match_score(distance_m: float, days_apart: float) -> float:
    dist_score = max(0.0, 1.0 - distance_m / MATCH_RADIUS_M)
    time_score = max(0.0, 1.0 - abs(days_apart) / MATCH_WINDOW_DAYS)
    return 0.5 * dist_score + 0.5 * time_score


def _attach_other(
    suggestion: MatchSuggestion, source_id: str, db: Session, viewer: Optional[User]
) -> MatchSuggestionResponse:
    """Hydrate the suggestion with the 'other side' request (the one that's NOT source)."""
    other_id = suggestion.found_id if suggestion.lost_id == source_id else suggestion.lost_id
    other = db.query(UrgentRequest).filter(UrgentRequest.id == other_id).first()
    if other:
        other.author = db.query(User).filter(User.id == other.author_id).first()
    payload = MatchSuggestionResponse.model_validate(suggestion)
    payload.other = _public_view(other, viewer) if other else None
    return payload


@router.get("/{request_id}/potential-matches", response_model=List[MatchSuggestionResponse])
def potential_matches(
    request_id: str,
    db: Annotated[Session, Depends(get_db)],
    viewer: Annotated[Optional[User], Depends(get_current_user_optional)],
):
    src = db.query(UrgentRequest).filter(UrgentRequest.id == request_id).first()
    if not src:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")

    # Only lost/found participate in cross-matching; everything else returns empty.
    if src.type == UrgentType.LOST_PET:
        other_type = UrgentType.INJURED_STRAY
    elif src.type == UrgentType.INJURED_STRAY:
        other_type = UrgentType.LOST_PET
    else:
        return []

    if src.lat is None or src.lng is None or src.species is None:
        return []

    # Bounding box prefilter for the haversine narrow-pass.
    cutoff_lo = src.created_at - timedelta(days=MATCH_WINDOW_DAYS)
    cutoff_hi = src.created_at + timedelta(days=MATCH_WINDOW_DAYS)

    candidates = (
        db.query(UrgentRequest)
        .filter(
            UrgentRequest.type == other_type,
            UrgentRequest.species == src.species,
            UrgentRequest.status == UrgentStatus.OPEN,
            *_bounding_box(src.lat, src.lng, MATCH_RADIUS_M),
            UrgentRequest.created_at >= cutoff_lo,
            UrgentRequest.created_at <= cutoff_hi,
        )
        .all()
    )

    # Anyone can file a report at a chosen spot and read these scores, so the distance
    # (and with it the score) uses the candidate's public, rounded position only.
    scored = []
    for c in candidates:
        d = _public_distance_m(src.lat, src.lng, c)
        if d > MATCH_RADIUS_M:
            continue
        days = (src.created_at - c.created_at).total_seconds() / 86400.0
        scored.append((c, d, days, round(_match_score(d, days), 2)))

    scored.sort(key=lambda x: x[3], reverse=True)
    scored = scored[:MATCH_TOP_N]

    # Persist suggestions (dedupe by (lost_id, found_id)). Skip ones already resolved/rejected.
    out: List[MatchSuggestion] = []
    for c, _d, _days, score in scored:
        lost_id = src.id if src.type == UrgentType.LOST_PET else c.id
        found_id = c.id if src.type == UrgentType.LOST_PET else src.id
        existing = (
            db.query(MatchSuggestion)
            .filter(MatchSuggestion.lost_id == lost_id, MatchSuggestion.found_id == found_id)
            .first()
        )
        if existing:
            if existing.status == MatchStatus.SUGGESTED:
                existing.score = score  # rows saved before scores used rounded positions
                out.append(existing)
            # confirmed/rejected pairs are hidden from candidate list
            continue
        row = MatchSuggestion(lost_id=lost_id, found_id=found_id, score=score)
        db.add(row)
        db.flush()
        out.append(row)
    db.commit()

    return [_attach_other(s, src.id, db, viewer) for s in out]


@router.post("/matches/{suggestion_id}/confirm", response_model=MatchSuggestionResponse)
def confirm_match(
    suggestion_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    sug = db.query(MatchSuggestion).filter(MatchSuggestion.id == suggestion_id).first()
    if not sug:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Predlog nije pronađen")
    lost = db.query(UrgentRequest).filter(UrgentRequest.id == sug.lost_id).first()
    found = db.query(UrgentRequest).filter(UrgentRequest.id == sug.found_id).first()
    if not lost or not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    if (
        current_user.id not in (lost.author_id, found.author_id)
        and current_user.role.value != "admin"
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")

    lost.status = UrgentStatus.RESOLVED
    found.status = UrgentStatus.RESOLVED
    sug.status = MatchStatus.CONFIRMED
    sug.confirmed_by_user_id = current_user.id
    sug.confirmed_at = datetime.utcnow()

    # Auto-dismiss any other open suggestions touching either side of this pair.
    stale = (
        db.query(MatchSuggestion)
        .filter(
            MatchSuggestion.id != sug.id,
            MatchSuggestion.status == MatchStatus.SUGGESTED,
            (
                (MatchSuggestion.lost_id == lost.id) | (MatchSuggestion.lost_id == found.id) |
                (MatchSuggestion.found_id == lost.id) | (MatchSuggestion.found_id == found.id)
            ),
        )
        .all()
    )
    for s in stale:
        s.status = MatchStatus.REJECTED

    db.commit()
    db.refresh(sug)
    # "Other" is relative to the caller's own report (the lost one if they wrote both, or are admin).
    source_id = found.id if current_user.id == found.author_id and current_user.id != lost.author_id else lost.id
    return _attach_other(sug, source_id, db, current_user)


@router.post("/matches/{suggestion_id}/reject", response_model=MatchSuggestionResponse)
def reject_match(
    suggestion_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    sug = db.query(MatchSuggestion).filter(MatchSuggestion.id == suggestion_id).first()
    if not sug:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Predlog nije pronađen")
    lost = db.query(UrgentRequest).filter(UrgentRequest.id == sug.lost_id).first()
    found = db.query(UrgentRequest).filter(UrgentRequest.id == sug.found_id).first()
    if not lost or not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zahtev nije pronađen")
    if (
        current_user.id not in (lost.author_id, found.author_id)
        and current_user.role.value != "admin"
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")

    sug.status = MatchStatus.REJECTED
    db.commit()
    db.refresh(sug)
    # "Other" is relative to the caller's own report (the lost one if they wrote both, or are admin).
    source_id = found.id if current_user.id == found.author_id and current_user.id != lost.author_id else lost.id
    return _attach_other(sug, source_id, db, current_user)
