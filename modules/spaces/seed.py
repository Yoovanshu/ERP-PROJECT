"""Demo halls. Every hall here is marked demo until the real room list is entered."""
from .models import Building, Venue

HALLS = [
    # name, kind, capacity, facilities, bookable_by
    ("Hall 1", "lecture_hall", 90, ["projector", "ac", "mic", "whiteboard"], ["faculty", "office_bearer", "office_staff"]),
    ("Hall 2", "lecture_hall", 80, ["projector", "ac", "whiteboard"], ["faculty", "office_bearer", "office_staff"]),
    ("Hall 3", "lecture_hall", 80, ["projector", "ac", "mic", "whiteboard"], ["faculty", "office_bearer", "office_staff"]),
    ("Hall 4", "lecture_hall", 75, ["projector", "whiteboard"], ["faculty", "office_bearer", "office_staff"]),
    ("Hall 5", "lecture_hall", 70, ["projector", "ac", "whiteboard"], ["faculty", "office_bearer", "office_staff"]),
    ("Hall 6", "lecture_hall", 70, ["projector", "whiteboard", "recording"], ["faculty", "office_bearer", "office_staff"]),
    ("Seminar Room", "seminar_room", 40, ["projector", "ac", "mic", "video_conf"], ["faculty", "office_bearer", "office_staff"]),
    ("Computer Lab", "lab", 45, ["computers", "projector", "ac"], ["faculty", "office_staff"]),
    ("Conference Room", "conference", 20, ["video_conf", "ac", "projector"], ["faculty", "office_staff"]),
]


def seed_demo(ctx):
    building, _ = Building.objects.get_or_create(name="Department of Commerce (demo layout)")
    venues = []
    for order, (name, kind, capacity, facilities, bookers) in enumerate(HALLS, start=1):
        venue, _ = Venue.objects.update_or_create(name=name, defaults={
            "building": building, "kind": kind, "capacity": capacity, "facilities": facilities, "bookable_by": bookers,
            "order": order, "is_demo": True, "min_notice_hours": 24, "max_duration_hours": 4 if kind != "conference" else 3,
            "buffer_minutes": 15, "floor": "Ground floor" if order <= 3 else "First floor",
        })
        venues.append(venue)
    ctx["venues"] = venues
    return f"{len(venues)} demo halls"
