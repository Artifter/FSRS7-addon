"""The entries of the Tools › FSRS-7 Sync menu, as messages also call them."""
SETTINGS = "Settings"
ADAPT = "Adapt FSRS-7 to my memory (optimize)"
MOVE = "Move my cards to FSRS-7 dates (reschedule)"
PROGRESS = "My progress"
CHECK = "Check my cards"
SWITCH_ON = "Switch FSRS-7 on"
SWITCH_OFF = "Switch FSRS-7 off for now"
REMOVE = "Remove FSRS-7 completely"
REPAIR = "Repair FSRS-7 data"
ONLY = "Only the decks FSRS-7 is used for are counted."


def cards(n):
    return f"{n:,} card{'' if n == 1 else 's'}"
