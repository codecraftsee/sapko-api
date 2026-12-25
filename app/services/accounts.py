"""Deleting an account and everything that belongs to it."""
from sqlalchemy.orm import Session

from app.models import (
    AdoptionListing,
    DonorRegistration,
    MatchSuggestion,
    Message,
    Pet,
    PetPhoto,
    UrgentRequest,
    UrgentRequestPhoto,
    User,
)


def delete_account(db: Session, user: User) -> list[str]:
    """Delete the user with their pets, listings, donor registrations, requests and messages.

    Rows are deleted explicitly instead of relying on ON DELETE CASCADE, which SQLite
    ignores by default. Does not commit. Returns the photo URLs to remove from storage
    once the commit succeeds.
    """
    pet_ids = [pid for (pid,) in db.query(Pet.id).filter(Pet.owner_id == user.id)]
    request_ids = [rid for (rid,) in db.query(UrgentRequest.id).filter(UrgentRequest.author_id == user.id)]
    listing_ids = [lid for (lid,) in db.query(AdoptionListing.id).filter(AdoptionListing.pet_id.in_(pet_ids))]
    urls = [u for (u,) in db.query(PetPhoto.url).filter(PetPhoto.pet_id.in_(pet_ids))]
    urls += [u for (u,) in db.query(UrgentRequestPhoto.url).filter(UrgentRequestPhoto.request_id.in_(request_ids))]

    def delete(query) -> None:
        query.delete(synchronize_session=False)

    def clear(query, values: dict) -> None:
        query.update(values, synchronize_session=False)

    # Other people's rows only lose the link to this user's posts.
    clear(db.query(MatchSuggestion).filter(MatchSuggestion.confirmed_by_user_id == user.id),
          {MatchSuggestion.confirmed_by_user_id: None})
    clear(db.query(Message).filter(Message.related_listing_id.in_(listing_ids)), {Message.related_listing_id: None})
    clear(db.query(Message).filter(Message.related_request_id.in_(request_ids)), {Message.related_request_id: None})

    delete(db.query(MatchSuggestion).filter(
        MatchSuggestion.lost_id.in_(request_ids) | MatchSuggestion.found_id.in_(request_ids)))
    delete(db.query(Message).filter((Message.from_user_id == user.id) | (Message.to_user_id == user.id)))
    delete(db.query(AdoptionListing).filter(AdoptionListing.id.in_(listing_ids)))
    delete(db.query(DonorRegistration).filter(DonorRegistration.pet_id.in_(pet_ids)))
    delete(db.query(PetPhoto).filter(PetPhoto.pet_id.in_(pet_ids)))
    delete(db.query(UrgentRequestPhoto).filter(UrgentRequestPhoto.request_id.in_(request_ids)))
    delete(db.query(Pet).filter(Pet.id.in_(pet_ids)))
    delete(db.query(UrgentRequest).filter(UrgentRequest.id.in_(request_ids)))
    db.delete(user)
    return urls
