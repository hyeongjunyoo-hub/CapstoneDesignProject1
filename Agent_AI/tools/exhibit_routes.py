"""Closed exhibit routes. Position is relative to the chosen radius, rotation is in UE degrees."""
from bisect import bisect_left
from itertools import accumulate
import math

# Half-extents in radius units, loop frames at 24 fps, maximum banking angle.
PROFILES = {
    1: (1.01, .655, .16, 440, 4),
    2: (.82, .67, .055, 468, 0),
    3: (.98, .69, .075, 504, 4),
    5: (.66, .52, 0, 720, 0),
    6: (1.00, .97, .243, 582, 4),
    7: (.97, .81, .085, 504, 4),
    8: (1.09, .83, .098, 648, 9),
}


def create_route(number):
    if number == 4:
        # Five small rises over five native bell cycles (103 frames at 30 fps each).
        return [[0, 0, .035 * math.sin(5 * math.tau * f / 412), 0, 0, 0]
                for f in range(413)]
    a, b, height, frames, banking = PROFILES[number]

    def position(u):
        return (a * math.cos(u), b * math.sin(u), height * math.sin(u * 2))

    samples = 4096
    points = [position(i * math.tau / samples) for i in range(samples + 1)]
    distances = [0, *accumulate(math.dist(p, q) for p, q in zip(points, points[1:]))]
    route = []
    for frame in range(frames + 1):
        distance = frame * distances[-1] / frames
        idx = min(samples, max(1, bisect_left(distances, distance)))
        frac = (distance - distances[idx - 1]) / (distances[idx] - distances[idx - 1])
        u = math.tau * (idx - 1 + frac) / samples
        dx, dy, dz = -a * math.sin(u), b * math.cos(u), 2 * height * math.cos(2 * u)
        # Continuous heading even across the +/-180-degree boundary.
        yaw = math.degrees(u + math.pi/2 + math.atan2((1-b/a)*math.cos(u)*math.sin(u),
                                                     math.sin(u)**2 + b/a*math.cos(u)**2))
        slope = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
        pitch = 0 if number in (2, 5) else slope * (.56 if number == 6 else .8)
        roll = -banking * (b / math.hypot(dx, dy))**3
        route.append([*position(u), roll, pitch, yaw])
    return [[round(v, 7) for v in row] for row in route]


def measure(route, radius=300):
    steps = [(math.dist(a[:3], b[:3]) * radius * 24, abs(b[5] - a[5]))
             for a, b in zip(route, route[1:])]
    return {'span_cm': [round((max(col)-min(col))*radius, 2) for col in list(zip(*route))[:3]],
            'speed_cm_s': [round(min(v for v,_ in steps), 2), round(max(v for v,_ in steps), 2)],
            'max_yaw_step_deg': round(max(turn for _,turn in steps), 3),
            'path_seconds': (len(route)-1)/24}
