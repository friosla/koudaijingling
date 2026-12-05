"""Session-local movement queue for the native companion actor."""
from collections import deque

from cutscene import ACTION_DIRECTIONS, DIRECTIONS
from map_fixture import number, record

PET_ACTOR = 2


class PetFollow:
    def __init__(self):
        self.pet_pos = None
        self.pet_trail = deque()
        self.pet_direction = ACTION_DIRECTIONS[0]

    def reset_pet_follow(self, position):
        self.pet_pos = position
        self.pet_trail.clear()
        self.pet_direction = ACTION_DIRECTIONS[0]  # Spawn action 0 faces down.

    def follow_step(self, previous):
        self.pet_trail.append(previous)
        target = self.pet_trail.popleft()
        current = self.pet_pos
        self.pet_pos = target
        if target == current:
            return b''
        direction = current and DIRECTIONS.get((target[0] - current[0], target[1] - current[1]))
        if direction:
            # OO00OO.java:1060–1074; OO0O0O.java:227–268: prefix 0, actor, digit.
            step = record(5, number(0) + number(PET_ACTOR) + number(direction))
            # OO0O0O.java:305–330: a changed heading consumes the first digit.
            packet = step if direction == self.pet_direction else step + step
            self.pet_direction = direction
            return packet
        # OO00OO.java:1079–1090, 2000–2009: actor, x, y, two reserved fields, action.
        self.pet_direction = ACTION_DIRECTIONS[0]
        return record(7, b''.join(map(number, (PET_ACTOR, *target, 0, 0, 0))))
