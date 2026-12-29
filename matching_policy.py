"""The founder-agreed rubric. Pure, versioned and shared by previews and live matching."""

VERSION = "stageviva-career-v2"
WEIGHTS = {"primary": 65, "secondary": 15, "preferred": 10, "preferences": 10}
FIT_ANCHORS = (
    (-30, 0),
    (-25, 20),
    (-20, 40),
    (-15, 60),
    (-10, 75),
    (-5, 85),
    (0, 90),
    (5, 95),
    (10, 100),
)


def discipline_fit(have, need):
    if (
        type(have) not in {int, float}
        or type(need) not in {int, float}
        or not 1 <= have <= 100
        or not 1 <= need <= 100
    ):
        return None
    difference = have - need
    if difference <= -30:
        return 0.0
    if difference >= 10:
        return 100.0
    for (x1, y1), (x2, y2) in zip(FIT_ANCHORS, FIT_ANCHORS[1:]):
        if difference <= x2:
            return y1 + (difference - x1) / (x2 - x1) * (y2 - y1)


def priority(row):
    if row.get("primary") is True or row.get("priority") == "primary":
        return "primary"
    if row.get("primary") is False or row.get("priority") == "secondary":
        return "secondary"
    return "primary" if row.get("importance") == "essential" else "secondary"
