"""Panel data and Japanese manga reading order."""

from dataclasses import dataclass


@dataclass
class Panel:
    x: int
    y: int
    width: int
    height: int
    polygons: list | None = None

    def as_dict(self):
        return {key: value for key, value in vars(self).items() if value is not None}


def reading_order(panels):
    rows = []
    for panel in sorted(panels, key=lambda item: item.y):
        row = next((row for row in rows if abs(panel.y - row[0].y) <=
                    max(4, min(panel.height, row[0].height) * .25)), None)
        if row is None:
            rows.append([panel])
        else:
            row.append(panel)
    return [panel for row in rows for panel in sorted(row, key=lambda item: item.x, reverse=True)]
