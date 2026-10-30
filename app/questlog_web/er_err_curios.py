"""Player-facing joins between ERR Curio systems and regulation items."""

CURIO_GOODS = {
    "Academy": ("Academy Curio", "Sealed Academy Curio"),
    "Dragonscale": ("Dragonscale Curio", "Sealed Dragonscale Curio"),
    "Fanatic": ("Fanatic's Curio", "Sealed Fanatic's Curio"),
    "Gate": ("Gate Curio", "Sealed Gate Curio"),
    "Knifeprint": ("Knifeprint Curio", "Sealed Knifeprint Curio"),
    "Physician": ("Physician's Curio", "Physician's Sealed Curio"),
    "Poacher": ("Poacher's Curio", "Sealed Poacher's Curio"),
    "Ranah": ("Curio of Ranah", "Sealed Curio of Ranah"),
    "Scadutear": ("Scadutear Curio", "Sealed Scadutear Curio"),
}

CURIO_ROUTE_ANCHORS = {
    "Gate": (
        "Theatre of the Divine Beast",
        "Navigation anchor after the Divine Beast Dancing Lion arena; the Curio is near the initially sealed gate.",
    ),
    "Physician": (
        "Storehouse, First Floor",
        "Navigation anchor for the Specimen Storehouse route; take the western elevator and continue to the altar in the jar room.",
    ),
    "Ranah": (
        "Cerulean Coast Cross",
        "Navigation anchor only; defeat the Cemetery Shade north of this Site of Grace for the Curio.",
    ),
}


def curio_goods_names(name):
    return CURIO_GOODS.get(str(name or "").strip(), ("", ""))


def curio_name_for_goods(name):
    wanted = str(name or "").strip().casefold()
    return next((
        curio_name for curio_name, goods_names in CURIO_GOODS.items()
        if wanted in {goods_name.casefold() for goods_name in goods_names}
    ), "")
