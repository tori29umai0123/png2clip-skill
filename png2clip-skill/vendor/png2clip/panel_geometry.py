"""Polyline cuts and reversible polygon merging for comic panels."""

import math


def _cross(first, second):
    return first[0] * second[1] - first[1] * second[0]


def _subtract(first, second):
    return (first[0] - second[0], first[1] - second[1])


def _intersection(first, second, third, fourth):
    direction = _subtract(second, first)
    edge = _subtract(fourth, third)
    denominator = _cross(direction, edge)
    if abs(denominator) < 1e-8:
        return None
    offset = _subtract(third, first)
    along = _cross(offset, edge) / denominator
    across = _cross(offset, direction) / denominator
    if -1e-8 <= along <= 1 + 1e-8 and -1e-8 <= across <= 1 + 1e-8:
        return along, (first[0] + direction[0] * along, first[1] + direction[1] * along)
    return None


def _area(polygon):
    return abs(sum(_cross(point, polygon[(index + 1) % len(polygon)])
                   for index, point in enumerate(polygon))) / 2


def _inside(polygon, point):
    x, y = point
    result = False
    previous = polygon[-1]
    for current in polygon:
        if (current[1] > y) != (previous[1] > y):
            edge_x = current[0] + (y - current[1]) * (previous[0] - current[0]) / (previous[1] - current[1])
            if x < edge_x:
                result = not result
        previous = current
    return result


def _self_intersects(points):
    for index in range(len(points) - 1):
        for other in range(index + 2, len(points) - 1):
            if _intersection(points[index], points[index + 1],
                             points[other], points[other + 1]):
                return True
    return False


def _boundary_arc(polygon, start, end):
    result = [start[3]]
    index = (start[2] + 1) % len(polygon)
    finish = (end[2] + 1) % len(polygon)
    while index != finish:
        result.append(polygon[index])
        index = (index + 1) % len(polygon)
    result.append(end[3])
    return result


def _split_polygon(polygon, path):
    reach = max(max(abs(value) for point in polygon for value in point), 100) * 4
    first_vector = _subtract(path[1], path[0])
    last_vector = _subtract(path[-1], path[-2])
    first_length = math.hypot(*first_vector)
    last_length = math.hypot(*last_vector)
    extended = [(path[0][0] - first_vector[0] * reach / first_length,
                 path[0][1] - first_vector[1] * reach / first_length),
                *path,
                (path[-1][0] + last_vector[0] * reach / last_length,
                 path[-1][1] + last_vector[1] * reach / last_length)]
    crossings = []
    for segment in range(len(extended) - 1):
        for edge in range(len(polygon)):
            hit = _intersection(extended[segment], extended[segment + 1],
                                polygon[edge], polygon[(edge + 1) % len(polygon)])
            if hit and all(math.dist(hit[1], previous[3]) > .01 for previous in crossings):
                crossings.append((segment, hit[0], edge, hit[1]))
    if len(crossings) != 2:
        return None
    entry, exit_point = sorted(crossings)
    if entry[2] == exit_point[2]:
        return None
    inside_path = [entry[3], *extended[entry[0] + 1:exit_point[0] + 1], exit_point[3]]
    if any(not _inside(polygon, point) for point in inside_path[1:-1]):
        return None
    first = _boundary_arc(polygon, entry, exit_point) + list(reversed(inside_path))[1:-1]
    second = _boundary_arc(polygon, exit_point, entry) + inside_path[1:-1]
    original_area = _area(polygon)
    minimum_area = max(16, original_area * .01)
    if min(_area(first), _area(second)) < minimum_area:
        return None
    if _area(first) + _area(second) > original_area * 1.01:
        return None
    return first, second


def panel_from_polygons(polygons):
    x_values = [point[0] for polygon in polygons for point in polygon]
    y_values = [point[1] for polygon in polygons for point in polygon]
    left, top = math.floor(min(x_values) + 1e-6), math.floor(min(y_values) + 1e-6)
    right, bottom = math.ceil(max(x_values) - 1e-6), math.ceil(max(y_values) - 1e-6)
    return {"x": left, "y": top, "width": right - left, "height": bottom - top, "polygons": polygons}


def split_panel(polygons, path):
    if not 2 <= len(path) <= 10 or any(math.dist(first, second) < 1 for first, second in zip(path, path[1:])):
        raise ValueError("カット線は異なる2〜10点で指定してください")
    if _self_intersects(path):
        raise ValueError("カット線が交差しています")
    if len(polygons) != 1:
        raise ValueError("複数の領域を含むコマは、そのままでは分割できません")
    result = _split_polygon(polygons[0], path)
    if result is None:
        raise ValueError("カット線をコマの両端まで横切るように引いてください")
    return [panel_from_polygons([polygon]) for polygon in result]


def _key(point):
    return round(point[0], 4), round(point[1], 4)


def _joined_rectangles(polygons):
    bounds = []
    for polygon in polygons:
        x_values = sorted({point[0] for point in polygon})
        y_values = sorted({point[1] for point in polygon})
        if len(polygon) != 4 or len(x_values) != 2 or len(y_values) != 2:
            return None
        if {_key(point) for point in polygon} != {
                _key((x, y)) for x in x_values for y in y_values}:
            return None
        bounds.append((x_values[0], y_values[0], x_values[1], y_values[1]))
    width = min(right - left for left, _, right, _ in bounds)
    height = min(bottom - top for _, top, _, bottom in bounds)
    tolerance = max(4, min(width, height) * .05)
    same_row = (max(top for _, top, _, _ in bounds) - min(top for _, top, _, _ in bounds) <= tolerance
                and max(bottom for _, _, _, bottom in bounds) - min(bottom for _, _, _, bottom in bounds) <= tolerance)
    same_column = (max(left for left, _, _, _ in bounds) - min(left for left, _, _, _ in bounds) <= tolerance
                   and max(right for _, _, right, _ in bounds) - min(right for _, _, right, _ in bounds) <= tolerance)
    if same_row:
        intervals = sorted((left, right) for left, _, right, _ in bounds)
        if any(next_left - right > max(40, width * .5)
               for (_, right), (next_left, _) in zip(intervals, intervals[1:])):
            return None
    elif same_column:
        intervals = sorted((top, bottom) for _, top, _, bottom in bounds)
        if any(next_top - bottom > max(40, height * .5)
               for (_, bottom), (next_top, _) in zip(intervals, intervals[1:])):
            return None
    else:
        return None
    left = min(item[0] for item in bounds)
    top = min(item[1] for item in bounds)
    right = max(item[2] for item in bounds)
    bottom = max(item[3] for item in bounds)
    return [[(left, top), (right, top), (right, bottom), (left, bottom)]]


def merge_panels(panels):
    polygons = [polygon for panel in panels for polygon in panel]
    if len(polygons) < 2:
        raise ValueError("結合するコマを2つ以上選択してください")
    edges = {}
    for polygon in polygons:
        for first, second in zip(polygon, polygon[1:] + polygon[:1]):
            start, end = _key(first), _key(second)
            key = tuple(sorted((start, end)))
            edges.setdefault(key, []).append((start, end))
    remaining = [item[0] for item in edges.values() if len(item) == 1]
    if remaining:
        points = {start for start, _ in remaining} | {end for _, end in remaining}
        if len(remaining) == len(points):
            outline = [remaining[0][0]]
            while len(outline) <= len(remaining):
                next_edge = next(((start, end) for start, end in remaining if start == outline[-1]), None)
                if next_edge is None:
                    break
                if next_edge[1] == outline[0]:
                    if len(outline) == len(remaining):
                        return panel_from_polygons([outline])
                    break
                outline.append(next_edge[1])
    joined = _joined_rectangles(polygons)
    return panel_from_polygons(joined or polygons)
