from typing import Annotated, List
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
from app.models.pet import Pet
from app.models.photo import PetPhoto
from app.schemas.pet import PetCreate, PetUpdate, PetResponse, PetPhotoResponse
from app.dependencies import get_current_user
from app.services.storage import save_upload, delete_stored, ensure_photo_capacity, reorder_photos

router = APIRouter(prefix="/api/pets", tags=["pets"])


def _get_owned_pet(pet_id: str, user: User, db: Session) -> Pet:
    pet = db.query(Pet).filter(Pet.id == pet_id).first()
    if not pet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ljubimac nije pronađen")
    if pet.owner_id != user.id and user.role.value != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Nije dozvoljeno")
    return pet


def _photo_count(pet_id: str, db: Session) -> int:
    return db.query(PetPhoto).filter(PetPhoto.pet_id == pet_id).count()


def _ordered_photos(pet_id: str, db: Session) -> List[PetPhoto]:
    return (
        db.query(PetPhoto)
        .filter(PetPhoto.pet_id == pet_id)
        .order_by(PetPhoto.sort_order, PetPhoto.created_at)
        .all()
    )


@router.get("", response_model=List[PetResponse])
def list_my_pets(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return db.query(Pet).filter(Pet.owner_id == current_user.id).order_by(Pet.created_at.desc()).all()


@router.post("", response_model=PetResponse, status_code=status.HTTP_201_CREATED)
def create_pet(
    data: PetCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    pet = Pet(owner_id=current_user.id, **data.model_dump())
    db.add(pet)
    db.commit()
    db.refresh(pet)
    return pet


@router.get("/{pet_id}", response_model=PetResponse)
def get_pet(pet_id: str, db: Annotated[Session, Depends(get_db)]):
    pet = db.query(Pet).filter(Pet.id == pet_id).first()
    if not pet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ljubimac nije pronađen")
    return pet


@router.put("/{pet_id}", response_model=PetResponse)
def update_pet(
    pet_id: str,
    data: PetUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    pet = _get_owned_pet(pet_id, current_user, db)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(pet, field, value)
    db.commit()
    db.refresh(pet)
    return pet


@router.delete("/{pet_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pet(
    pet_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    pet = _get_owned_pet(pet_id, current_user, db)
    urls = [p.url for p in pet.photos]
    db.delete(pet)
    db.commit()
    delete_stored(urls)


@router.post("/{pet_id}/photos", response_model=PetPhotoResponse, status_code=status.HTTP_201_CREATED)
async def upload_pet_photo(
    pet_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pet = _get_owned_pet(pet_id, current_user, db)
    ensure_photo_capacity(_photo_count(pet.id, db))  # fail fast, before processing the image
    url = await save_upload(file, subdir=f"pets/{pet.id}")
    try:
        # Other uploads to this pet may have landed during the await: lock the pet row
        # (serializes uploads per pet on Postgres; SQLite ignores it) and check again.
        db.query(Pet).filter(Pet.id == pet.id).with_for_update().one()
        ensure_photo_capacity(_photo_count(pet.id, db))
        last = db.query(func.max(PetPhoto.sort_order)).filter(PetPhoto.pet_id == pet.id).scalar()
        photo = PetPhoto(pet_id=pet.id, url=url, sort_order=0 if last is None else last + 1)
        db.add(photo)
        db.commit()
    except BaseException:
        db.rollback()
        delete_stored([url])
        raise
    db.refresh(photo)
    return photo


@router.delete("/{pet_id}/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pet_photo(
    pet_id: str,
    photo_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    _get_owned_pet(pet_id, current_user, db)
    photo = db.query(PetPhoto).filter(PetPhoto.id == photo_id, PetPhoto.pet_id == pet_id).first()
    if not photo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fotografija nije pronađena")
    url = photo.url
    db.delete(photo)
    db.flush()
    reorder_photos(_ordered_photos(pet_id, db))
    db.commit()
    delete_stored([url])


@router.post("/{pet_id}/photos/{photo_id}/cover", response_model=List[PetPhotoResponse])
def set_pet_cover_photo(
    pet_id: str,
    photo_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    _get_owned_pet(pet_id, current_user, db)
    photos = _ordered_photos(pet_id, db)
    cover = next((p for p in photos if p.id == photo_id), None)
    if cover is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fotografija nije pronađena")
    ordered = reorder_photos(photos, first=cover)
    db.commit()
    return ordered
