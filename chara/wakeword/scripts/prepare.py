"""Explicit preparation, separate from generation and training."""

def training_ready(api):
    from brainbox.deciders import WakewordTraining

    statuses = {s.name: s for s in api.controllers.status().controllers}
    status = statuses.get("WakewordTraining")
    if status is None:
        return {
            "ready": False,
            "reason": "WakewordTraining not registered: update server code and restart BrainBox",
        }
    if not status.installed:
        return {"ready": False, "reason": "WakewordTraining image missing; run prepare"}
    return api.execute(WakewordTraining.new_task().readiness())


def prepare_worker(api, check_only=False):
    """Use the standard controller Install for both shared resource groups."""
    readiness = training_ready(api)
    if readiness["ready"] or check_only:
        return readiness
    statuses = {s.name: s for s in api.controllers.status().controllers}
    if "WakewordTraining" not in statuses:
        raise RuntimeError(readiness["reason"])
    key = api.controllers.install.start("WakewordTraining")
    for item in api.controllers.install.follow_report(key):
        print(item, flush=True)
    api.controllers.install.join(key)
    return training_ready(api)


def prepare_training(api, check_only=False):
    return prepare_worker(api, check_only)


def prepare_generation(api, *, settings, check_only=False):
    from ..generation.environment import check, ready, setup, show
    if not check_only:
        setup(api, settings)
    rows = check(api, settings)
    show(rows)
    return {"ready": ready(rows)}
