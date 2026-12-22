"""Spaces holds halls and when they are used. It links to no person; only the names of places. Board lines for classes may name a teacher (see the guide)."""

from core.modules import STAFF_TEXT

DECLARATIONS = []

EXEMPT = {
    "spaces.VenueOccupancy.detail": "The second line on the hall board, such as a teacher's name, is built from the timetable or a booking: " + STAFF_TEXT + ".",
    "spaces.Building": "Not personal: the name of a building.",
    "spaces.Venue": "Not personal: the name of a hall.",
}
