import os, time, random, string, json, urllib.request
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI()
TOKEN = os.getenv("BOT_TOKEN", "")
DOMAIN = os.getenv("DOMAIN", "https://dominobot-production.up.railway.app").rstrip("/")
rooms = {}

def all_tiles():
    return [[a, b] for a in range(7) for b in range(a, 7)]

def new_code():
    while True:
        c = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        if c not in rooms:
            return c

def deal(r, first=False, starter=None):
    while True:
        tiles = all_tiles()
        random.shuffle(tiles)
        n = len(r["players"])
        hands = [tiles[i*7:(i+1)*7] for i in range(n)]
        boneyard = tiles[n*7:]
        if first:
            # ضمان الشيش عند لاعب، مو في الاحتياطي
            holder = next((i for i, h in enumerate(hands) if [6, 6] in h), None)
            if holder is None:
                continue
            r["turn"] = holder
        else:
            r["turn"] = starter
        break
    r["hands"] = hands
    r["boneyard"] = boneyard
    r["board"] = []
    r["ends"] = [None, None]
    r["first_move"] = first
    r["passes"] = 0
    r["round_over"] = False
    r["message"] = ""
    r["deadline"] = time.time() + 30

def sync_scores(r):
    if len(r["players"]) == 4:
        for i, p in enumerate(r["players"]):
            p["score"] = r["team_scores"][i % 2]
            p["team"] = i % 2
    else:
        for i, p in enumerate(r["players"]):
            p["team"] = i

def end_round(r, winner, blocked=False):
    sums = [sum(a + b for a, b in h) for h in r["hands"]]
    points = sum(s for i, s in enumerate(sums) if i != winner)
    if blocked:
        points = max(0, points - sums[winner])
    if len(r["players"]) == 4:
        r["team_scores"][winner % 2] += points
    else:
        r["players"][winner]["score"] += points
    sync_scores(r)
    name = r["players"][winner]["name"]
    r["message"] = f"فاز {name} بالجولة وخذا {points} نقطة"
    r["next_starter"] = winner
    r["round_over"] = True
    r["next_at"] = time.time() + 5
    # الفوز بالمباراة عند 100
    if len(r["players"]) == 4:
        for t in range(2):
            if r["team_scores"][t] >= 100:
                names = " و ".join(p["name"] for i, p in enumerate(r["players"]) if i % 2 == t)
                r["match_winner"] = f"الفريق الفائز: {names}"
    else:
        for p in r["players"]:
            if p["score"] >= 100:
                r["match_winner"] = f"الفائز: {p['name']}"

def advance(r):
    r["turn"] = (r["turn"] + 1) % len(r["players"])
    r["deadline"] = time.time() + 30

def playable(r, tile):
    if not r["board"]:
        return (tile == [6, 6]) if r["first_move"] else True
    return r["ends"][0] in tile or r["ends"][1] in tile

def do_play(r, idx, tile, side):
    r["hands"][idx].remove(tile)
    a, b = tile
    if not r["board"]:
        r["board"] = [[a, b]]
        r["ends"] = [a, b]
    elif side == "L":
        other = b if a == r["ends"][0] else a
        r["board"].insert(0, [other, r["ends"][0]])
        r["ends"][0] = other
    else:
        other = b if a == r["ends"][1] else a
        r["board"].append([r["ends"][1], other])
        r["ends"][1] = other
    r["first_move"] = False
    r["passes"] = 0
    if not r["hands"][idx]:
        end_round(r, idx)
    else:
        advance(r)

def do_draw_or_pass(r, idx):
    if r["boneyard"]:
        r["hands"][idx].append(r["boneyard"].pop())
        r["deadline"] = time.time() + 30
        return "draw"
    r["passes"] += 1
    if r["passes"] >= len(r["players"]):
        sums = [sum(a + b for a, b in h) for h in r["hands"]]
        end_round(r, sums.index(min(sums)), blocked=True)
    else:
        advance(r)
    return "pass"

def check_timers(r):
    if not r.get("started") or r.get("match_winner"):
        return
    if r.get("round_over") and time.time() >= r.get("next_at", 0):
        r["round"] += 1
        deal(r, first=False, starter=r["next_starter"])
        return
    if not r.get("round_over") and time.time() > r.get("deadline", 0):
        idx = r["turn"]
        moves = [t for t in r["hands"][idx] if playable(r, t)]
        if moves:
            t = moves[0]
            side = "L" if r["board"] and r["ends"][0] in t else "R"
            do_play(r, idx, t, side)
        else:
            do_draw_or_pass(r, idx)

def find(r, user):
    return next((i for i, p in enumerate(r["players"]) if str(p["id"]) == str(user)), None)

@app.get("/")
@app.get("/game")
def game():
    with open("static/game.html", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.post("/api/create")
async def create(req: Request):
    d = await req.json()
    code = new_code()
    rooms[code] = {
        "code": code, "host": str(d["user"]), "started": False,
        "players": [{"id": str(d["user"]), "name": d.get("name", "لاعب"), "score": 0, "team": 0}],
        "team_scores": [0, 0], "round": 1, "board": [], "ends": [None, None],
        "hands": [], "boneyard": [], "turn": 0, "match_winner": "", "message": "",
        "round_over": False, "first_move": True, "passes": 0, "deadline": 0,
    }
    return {"room": code}

@app.post("/api/join")
async def join(req: Request):
    d = await req.json()
    r = rooms.get(d.get("room", ""))
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    if find(r, d["user"]) is None:
        if r["started"]:
            return JSONResponse({"error": "اللعبة بدأت"}, status_code=400)
        if len(r["players"]) >= 4:
            return JSONResponse({"error": "الغرفة مليانة"}, status_code=400)
        r["players"].append({"id": str(d["user"]), "name": d.get("name", "لاعب"), "score": 0, "team": len(r["players"])})
    return {"ok": True}

@app.post("/api/start")
async def start(req: Request):
    d = await req.json()
    r = rooms.get(d.get("room", ""))
    if not r or str(d["user"]) != r["host"]:
        return JSONResponse({"error": "فقط صاحب الغرفة يبدأ"}, status_code=400)
    if len(r["players"]) < 2:
        return JSONResponse({"error": "تحتاج لاعبين على الأقل"}, status_code=400)
    for p in r["players"]:
        p["score"] = 0
    r["team_scores"] = [0, 0]
    r["round"] = 1
    r["match_winner"] = ""
    r["started"] = True
    sync_scores(r)
    deal(r, first=True)
    return {"ok": True}

@app.post("/api/restart")
async def restart(req: Request):
    d = await req.json()
    r = rooms.get(d.get("room", ""))
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    for p in r["players"]:
        p["score"] = 0
    r["team_scores"] = [0, 0]
    r["round"] = 1
    r["match_winner"] = ""
    sync_scores(r)
    deal(r, first=True)
    return {"ok": True}

@app.get("/api/state")
def state(room: str, user: str):
    r = rooms.get(room)
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة، سو غرفة جديدة"}, status_code=404)
    check_timers(r)
    me = find(r, user)
    return {
        "room": room, "started": r["started"], "host": r["host"] == str(user),
        "share": f"{DOMAIN}/game?room={room}",
        "players": [{"name": p["name"], "score": p["score"], "team": p["team"],
                     "count": len(r["hands"][i]) if r["hands"] else 0,
                     "turn": r["started"] and not r["round_over"] and r["turn"] == i}
                    for i, p in enumerate(r["players"])],
        "me": me,
        "hand": r["hands"][me] if me is not None and r["hands"] else [],
        "board": r["board"], "ends": r["ends"],
        "boneyard": len(r["boneyard"]),
        "my_turn": r["started"] and not r["round_over"] and not r["match_winner"] and me == r["turn"],
        "first_move": r["first_move"], "round": r["round"],
        "message": r["message"], "round_over": r["round_over"],
        "match_winner": r["match_winner"],
        "seconds": max(0, int(r["deadline"] - time.time())) if r["started"] and not r["round_over"] else 0,
    }

@app.post("/api/play")
async def play(req: Request):
    d = await req.json()
    r = rooms.get(d.get("room", ""))
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    idx = find(r, d["user"])
    tile = d["tile"]
    if idx != r["turn"] or r["round_over"] or r["match_winner"]:
        return JSONResponse({"error": "مو دورك"}, status_code=400)
    if tile not in r["hands"][idx] and tile[::-1] in r["hands"][idx]:
        tile = tile[::-1]
    if tile not in r["hands"][idx] or not playable(r, tile):
        return JSONResponse({"error": "هذا الحجر ما ينلعب هنا"}, status_code=400)
    side = d.get("side", "R")
    if r["board"]:
        if side == "L" and r["ends"][0] not in tile:
            side = "R"
        if side == "R" and r["ends"][1] not in tile:
            side = "L"
    do_play(r, idx, tile, side)
    return {"ok": True}

@app.post("/api/draw")
async def draw(req: Request):
    d = await req.json()
    r = rooms.get(d.get("room", ""))
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    idx = find(r, d["user"])
    if idx != r["turn"] or r["round_over"] or r["match_winner"]:
        return JSONResponse({"error": "مو دورك"}, status_code=400)
    return {"ok": True, "action": do_draw_or_pass(r, idx)}

@app.post("/webhook")
async def webhook(req: Request):
    d = await req.json()
    msg = d.get("message", {})
    if msg.get("text", "").startswith("/start") and TOKEN:
        payload = json.dumps({
            "chat_id": msg["chat"]["id"],
            "text": "أهلاً بك في الدومينو، اضغط وابدأ غرفة وادع أصحابك",
            "reply_markup": {"inline_keyboard": [[{"text": "العب دومينو", "web_app": {"url": f"{DOMAIN}/game"}}]]},
        }).encode()
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data=payload, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(request, timeout=10)
    return {"ok": True}

@app.on_event("startup")
def setup():
    if TOKEN:
        try:
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{TOKEN}/setWebhook?url={DOMAIN}/webhook", timeout=10)
        except Exception:
            pass
