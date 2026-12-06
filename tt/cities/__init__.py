"""Each city is a small module: its lines, how to read its live feed and alerts, where its schedule lives."""
from . import atlanta, boston, chicago, denver, london, minneapolis, newyork, sanfrancisco, sydney, tokyo, washington, yokohama

CITIES = {m.CITY["id"]: m for m in (chicago, newyork, tokyo, washington, sanfrancisco, boston, sydney, yokohama, london, atlanta, denver, minneapolis)}
ORDER = ["chicago", "newyork", "tokyo", "washington", "sanfrancisco", "boston", "sydney", "yokohama", "london", "atlanta", "denver", "minneapolis"]          # the order cities were added


def get(cid):
    return CITIES[cid]
