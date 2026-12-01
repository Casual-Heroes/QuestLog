"""Transactional pin switch for the exact existing Blade milestone pilot."""
import time

from sqlalchemy import insert, select, update

from . import collections_pilot, milestones, service


def change(db, owner, journey, pair, *, rollback=False, now=None):
    """Caller owns the transaction. Both producer changes commit together."""
    now = int(time.time()) if now is None else now
    old, new = pair["previous_producer"], pair["producer"]
    previous, desired = (new, old) if rollback else (old, new)
    service.require(pair["catalog_sha256"] == milestones.CATALOG_PIN, "cutover_binding_mismatch", 409)
    # The legacy write path also obtains its producer lock before the Journey.
    pilot = collections_pilot.pilot
    target = (pilot.c.owner_id == owner, pilot.c.journey_id == journey)
    legacy = db.execute(select(pilot).where(*target).with_for_update()).mappings().first()
    service.require(legacy is not None and legacy["game_build"] == pair["game_build"],
                    "cutover_binding_mismatch", 409)
    collections_pilot.bound(db, owner, journey, now, reviewed=legacy, write=True)
    pins = milestones.pins
    selector = (pins.c.journey_id == journey, pins.c.domain == "relic_milestones")
    current = db.execute(select(pins).where(*selector).with_for_update()).mappings().first()
    scope = dict(game_build=pair["game_build"], producer=new, catalog_sha256=milestones.CATALOG_PIN, ids="[2857]")
    service.require(current is None or all(current[key] == value for key, value in scope.items()),
                    "milestone_pin_drift", 409)
    active = bool(current and current["enabled"])
    if legacy["producer"] == desired and active == (not rollback):
        return
    service.require(legacy["producer"] == previous and active == rollback,
                    "matched_producer_state_required", 409)
    db.execute(update(pilot).where(*target).values(producer=desired))
    if current is None:
        db.execute(insert(pins).values(journey_id=journey, domain="relic_milestones", enabled=True, **scope))
    else:
        db.execute(update(pins).where(*selector).values(enabled=not rollback))
