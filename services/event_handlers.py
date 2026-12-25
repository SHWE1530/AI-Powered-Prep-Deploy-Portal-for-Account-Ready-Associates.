"""Register deterministic event-driven automation handlers on the PriorityEventBus."""

from models import AssociateProfile
from services.assignment_service import reconsider_pending_associates, run_auto_assignment
from services.event_bus import event_bus

_registered = False


def register_event_handlers() -> None:
    global _registered
    if _registered:
        return
    _registered = True

    def _on_associate_ready_for_matching(payload: dict) -> None:
        associate_id = payload.get("associate_id")
        if not associate_id:
            return
        profile = AssociateProfile.query.get(associate_id)
        if profile and not profile.get_active_client_assignment():
            run_auto_assignment(
                profile,
                trigger_reason=payload.get("reason", "Event-driven associate matching"),
            )

    def _on_vacancy_or_trainer_updated(payload: dict) -> None:
        reconsider_pending_associates(
            trigger_reason=payload.get("reason", "Vacancy or trainer availability updated")
        )

    event_bus.subscribe("ASSOCIATE_PROFILE_COMPLETED", _on_associate_ready_for_matching)
    event_bus.subscribe("ASSESSMENT_COMPLETED", _on_associate_ready_for_matching)
    event_bus.subscribe("CLIENT_VACANCY_AVAILABLE", _on_vacancy_or_trainer_updated)
    event_bus.subscribe("TRAINER_AVAILABILITY_UPDATED", _on_vacancy_or_trainer_updated)
