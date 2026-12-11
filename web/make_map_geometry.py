"""Build assets/map_geometry.json for map.html from the running API (comarques + vegueries).
Usage: python3 make_map_geometry.py [api_base]   (default http://localhost:8000)
Map px frame: equirectangular, x = lon*cos(lat0), y = -lat, scaled to 1000 px wide."""
import json, math, sys, urllib.request

API = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
get = lambda p: json.load(urllib.request.urlopen(API + p))
vegs = {v["id"]: v["name"] for v in get("/vegueries")}
coms = get("/comarques?include_geometry=true")

K = math.cos(math.radians(41.7))
def rings_of(g):
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return [r for poly in polys for r in poly]   # exterior + holes, [lon, lat]

raw = {c["name"]: [[(lon * K, -lat) for lon, lat in r] for r in rings_of(c["geometry"])] for c in coms}
xs = [x for rs in raw.values() for r in rs for x, _ in r]; ys = [y for rs in raw.values() for r in rs for _, y in r]
x0, y0 = min(xs), min(ys); S = 1000 / (max(xs) - x0)
W, H = 1000, round((max(ys) - y0) * S)
def rdp(p, eps):
    if len(p) < 3: return p
    (ax, ay), (bx, by) = p[0], p[-1]; dx, dy = bx - ax, by - ay; n = math.hypot(dx, dy) or 1e-9
    i, d = max(((i, abs(dy * (q[0] - ax) - dx * (q[1] - ay)) / n) for i, q in enumerate(p[1:-1], 1)), key=lambda t: t[1])
    return rdp(p[:i + 1], eps)[:-1] + rdp(p[i:], eps) if d > eps else [p[0], p[-1]]
def px(r):
    q = [((x - x0) * S, (y - y0) * S) for x, y in r]
    # Closed ring (first == last): RDP needs distinct ends, so split at the point farthest from the start.
    k = max(range(len(q)), key=lambda i: (q[i][0] - q[0][0]) ** 2 + (q[i][1] - q[0][1]) ** 2)
    q = rdp(q[:k + 1], 0.6)[:-1] + rdp(q[k:], 0.6)
    return [[round(x, 1), round(y, 1)] for x, y in q]

out = {"size": [W, H],
       "comarques": [{"name": c["name"], "vegueria": vegs[c["vegueria_id"]], "rings": [px(r) for r in raw[c["name"]]]} for c in coms],
       "vegueries": []}
def dissolve(rings):
    """Outline of a union of polygons: drop edges shared by two comarques, chain the rest into rings."""
    key = lambda p: (round(p[0], 6), round(p[1], 6))
    count = {}
    for r in rings:
        for a, b in zip(r, r[1:]):
            if key(a) != key(b): count[frozenset((key(a), key(b)))] = count.get(frozenset((key(a), key(b))), 0) + 1
    nxt = {}
    for e, n in count.items():
        if n == 1:
            a, b = tuple(e); nxt.setdefault(a, []).append(b); nxt.setdefault(b, []).append(a)
    out, seen = [], set()
    for start in list(nxt):
        for b0 in nxt[start]:
            if frozenset((start, b0)) in seen: continue
            ring, prev, cur = [start], start, b0
            seen.add(frozenset((start, b0)))
            while cur != start:
                ring.append(cur)
                cand = [q for q in nxt[cur] if frozenset((cur, q)) not in seen]
                if not cand: break
                seen.add(frozenset((cur, cand[0]))); prev, cur = cur, cand[0]
            if len(ring) > 3: out.append(ring + [start])
    return out

for vid, vname in vegs.items():
    rs = [px(r) for r in dissolve([r for c in coms if c["vegueria_id"] == vid for r in raw[c["name"]]])]
    out["vegueries"].append({"name": vname, "rings": rs})

# Landmarks: 8 extreme points of the outline (N, NE, E, SE, S, SW, W, NW).
pts = [p for v in out["vegueries"] for r in v["rings"] for p in r]
dirs = {"North": (0, -1), "North-east": (1, -1), "East (Cap de Creus)": (1, 0), "South-east": (1, 1),
        "South": (0, 1), "South-west": (-1, 1), "West": (-1, 0), "North-west": (-1, -1)}
out["landmarks"] = [{"id": i, "name": n + " extreme of the border", "x": p[0], "y": p[1]}
                    for i, (n, d) in enumerate(dirs.items(), 1) for p in [max(pts, key=lambda q: q[0] * d[0] + q[1] * d[1])]]
json.dump(out, open("assets/map_geometry.json", "w"), ensure_ascii=False, separators=(",", ":"))
print("size", out["size"], "vegueries", len(out["vegueries"]), "comarques", len(out["comarques"]), "landmarks", len(out["landmarks"]))
