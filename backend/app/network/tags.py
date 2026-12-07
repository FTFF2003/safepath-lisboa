"""OSM tags the project extracts and how they are grouped."""

# Section 4 of the specification.
SPEC_WAY_TAGS = [
    "highway", "sidewalk", "lit", "surface", "smoothness", "width", "incline",
    "kerb", "crossing", "foot", "maxspeed", "lanes",
]

# Added by the implementation: common OSM variants of the spec tags. Without them,
# sidewalk and crossing coverage would be under-counted.
EXTRA_WAY_TAGS = [
    "sidewalk:both", "sidewalk:left", "sidewalk:right",  # per-side sidewalk tagging
    "footway",                                          # footway=sidewalk / footway=crossing
    "name",
    # Note: `oneway` is not audited. OSMnx sets oneway=False on every edge of a walk network,
    # so its value is not an OSM observation.
]

# Simplification must not merge ways whose values differ in any of these tags, otherwise a
# segment mixes e.g. steps with footway or a crossing with a sidewalk.
SIMPLIFY_DIFFER_TAGS = [
    "highway", "footway", "sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right",
    "lit", "surface", "smoothness", "width", "incline", "kerb", "crossing", "foot",
    "maxspeed", "lanes", "tunnel",
]

# Nodes carrying any of these tags are kept as segment endpoints during simplification.
SIMPLIFY_KEEP_NODE_TAGS = ["highway", "crossing", "kerb", "barrier"]

# Motor-traffic road classes whose tunnels are excluded from the walk network unless they carry
# explicit pedestrian access (OSM often omits foot=no on urban road tunnels).
MOTOR_TUNNEL_CLASSES = {
    "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link",
}
FOOT_ALLOWED_VALUES = {"yes", "designated", "permissive"}

NODE_TAGS = ["highway", "crossing", "kerb", "barrier", "crossing:markings"]

# Point and polygon features (Section 4). layer name -> (OSM key, value or True for any).
FEATURE_QUERIES = {
    "street_lamp": ("highway", "street_lamp"),
    "crossing": ("highway", "crossing"),
    "tree": ("natural", "tree"),
    "tree_row": ("natural", "tree_row"),  # added: rows of trees mapped as lines
    "park": ("leisure", "park"),
    "shop": ("shop", True),
    "amenity": ("amenity", True),
}

# highway values for roads that carry motor traffic (tags like sidewalk, maxspeed, lanes apply).
ROAD_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service", "road", "busway",
}


def feature_tag_filter() -> dict:
    tags: dict[str, list | bool] = {}
    for key, value in FEATURE_QUERIES.values():
        if value is True:
            tags[key] = True
        elif tags.get(key) is not True:
            tags.setdefault(key, [])
            tags[key].append(value)
    return tags
