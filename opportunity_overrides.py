"""Owner field locks survive subsequent automatic source refreshes."""

import copy

EDITABLE_SECTIONS = {
    "identity",
    "location",
    "dates",
    "classification",
    "requirements",
    "contract_and_compensation",
    "application",
    "source",
}


def changes(before, after, path=()):
    result = []
    for key in set(before) | set(after):
        if not path and key not in EDITABLE_SECTIONS:
            continue
        a, b = before.get(key), after.get(key)
        if a == b:
            continue
        if (
            isinstance(a, dict)
            and isinstance(b, dict)
            and "value" not in a
            and "value" not in b
        ):
            result.extend(changes(a, b, (*path, key)))
        else:
            result.append(".".join((*path, key)))
    return result


def lock_changes(before, after, actor, at):
    after = copy.deepcopy(after)
    admin = after.setdefault("stageviva_admin", {})
    locks = admin.setdefault("field_locks", {})
    for path in changes(before, after):
        locks[path] = {"actor": actor, "at": at}
    return after


def apply_locks(previous, incoming):
    incoming = copy.deepcopy(incoming)
    for path in previous.get("stageviva_admin", {}).get("field_locks", {}):
        keys = path.split(".")
        if keys[0] not in EDITABLE_SECTIONS:
            continue
        current = previous
        for key in keys:
            if not isinstance(current, dict) or key not in current:
                break
            current = current[key]
        else:
            target = incoming
            for key in keys[:-1]:
                if not isinstance(target.get(key), dict):
                    target[key] = {}
                target = target[key]
            target[keys[-1]] = copy.deepcopy(current)
    if previous.get("stageviva_admin"):
        incoming["stageviva_admin"] = copy.deepcopy(previous["stageviva_admin"])
    if previous.get("stageviva_workflow"):
        incoming["stageviva_workflow"] = copy.deepcopy(previous["stageviva_workflow"])
    return incoming
