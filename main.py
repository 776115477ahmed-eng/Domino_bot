import os, json, time, random, string, urllib.request
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI()
TOKEN = os.getenv("BOT_TOKEN", "")
DOMAIN = os.getenv("DOMAIN", "https://dominobot-production.up.railway.app").rstrip("/")
rooms = {}

def code():
    while True:
        c = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        if c not in rooms:
            return c

def new_player(uid, name):
    return {"id": uid, "name": name or "لاعب", "hand": [], "score": 0, "rounds": 0, "team": 0}

def deal(r, first=False, starter=0):
    tiles = [[a, b] for a in range(7) for b in range(a, 7)]
    random.shuffle(tiles)
    for p in r["players"]:
        p["hand"] = [tiles.pop() for _ in range(7)]
    r["boneyard"] = tiles
    r["board"] = []
    r["passes"] = 0
    r["round_over"] = False
    r["results"] = []
    r["message"] = ""
    r["first_round"] = first
    if first:
        for i, p in enumerate(r["players"]):
            if [6, 6] in p["hand"]:
                starter = i
    r["turn"] = starter
    r["deadline"] = time.time() + 30

def end_round(r, winner, blocked=False):
    pts = sum(sum(t) for i, p in enumerate(r["players"]) if i != winner for t in p["hand"])
    if blocked:
        pts = max(0, pts - sum(sum(t) for t in r["players"][winner]["hand"]))
    n = len(r["players"])
    if n == 4:
        team = r["players"][winner]["team"]
        r["team_scores"][team] += pts
        for p in r["players"]:
            p["score"] = r["team_scores"][p["team"]]
        gained = [pts if p["team"] == team else 0 for p in r["players"]]
    else:
        r["players"][winner]["score"] += pts
        gained = [pts if i == winner else 0 for i in range(n)]
    r["players"][winner]["rounds"] += 1
    r["results"] = [{
        "name": p["name"], "score": p["score"], "rounds": p["rounds"],
        "gained": gained[i], "remaining": [list(t) for t in p["hand"]],
        "winner": i == winner
    } for i, p in enumerate(r["players"])]
    r["next_starter"] = winner
    r["round_over"] = True
    r["message"] = f"{r['players'][winner]['name']} فاز بالجولة وخذا {pts} نقطة"
    best = max(p["score"] for p in r["players"])
    if best >= 100:
        w = [p for p in r["players"] if p["score"] == best][0]
        r["match_winner"] = ("فريق " + w["name"]) if n == 4 else w["name"]

def advance(r):
    r["turn"] = (r["turn"] + 1) % len(r["players"])
    r["deadline"] = time.time() + 30

def playable(r, t):
    if not r["board"]:
        return (t == [6, 6]) if r["first_round"] else True
    return r["board"][0][0] in t or r["board"][-1][1] in t

def do_play(r, idx, tile, side):
    p = r["players"][idx]
    if tile not in p["hand"]:
        return "الحجر مو عندك"
    if not r["board"]:
        if r["first_round"] and tile != [6, 6]:
            return "أول جولة تبدأ بالشيش [6|6]"
        p["hand"].remove(tile)
        r["board"] = [list(tile)]
    elif side == "L":
        end = r["board"][0][0]
        if end not in tile:
            return "ما يركب على هذي الجهة"
        p["hand"].remove(tile)
        other = tile[1] if tile[0] == end else tile[0]
        r["board"].insert(0, [other, end])
    else:
        end = r["board"][-1][1]
        if end not in tile:
            return "ما يركب على هذي الجهة"
        p["hand"].remove(tile)
        other = tile[1] if tile[0] == end else tile[0]
        r["board"].append([end, other])
    r["passes"] = 0
    if not p["hand"]:
        end_round(r, idx)
    else:
        advance(r)
    return None

def do_draw(r, idx):
    if r["boneyard"]:
        r["players"][idx]["hand"].append(r["boneyard"].pop())
        r["deadline"] = time.time() + 30
    else:
        r["passes"] += 1
        if r["passes"] >= len(r["players"]):
            sums = [sum(sum(t) for t in p["hand"]) for p in r["players"]]
            end_round(r, sums.index(min(sums)), blocked=True)
        else:
            advance(r)

def timeout(r):
    if r["started"] and not r["round_over"] and not r["match_winner"] and time.time() > r["deadline"]:
        idx = r["turn"]
        moves = [t for t in r["players"][idx]["hand"] if playable(r, t)]
        if moves:
            t = moves[0]
            side = "R"
            if r["board"] and r["board"][-1][1] not in t:
                side = "L"
            do_play(r, idx, list(t), side)
        else:
            do_draw(r, idx)

@app.get("/")
@app.get("/game")
def home():
    with open("static/game.html", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.post("/api/create")
async def create(req: Request):
    d = await req.json()
    c = code()
    rooms[c] = {"host": d["user"], "players": [new_player(d["user"], d.get("name"))],
                "started": False, "board": [], "boneyard": [], "turn": 0,
                "team_scores": [0, 0], "round_over": False, "results": [],
                "message": "", "match_winner": "", "first_round": True,
                "passes": 0, "deadline": 0, "next_starter": 0, "round": 1}
    return {"room": c}

@app.post("/api/join")
async def join(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    if any(p["id"] == d["user"] for p in r["players"]):
        return {"ok": True}
    if r["started"]:
        return JSONResponse({"error": "اللعبة بدأت"}, status_code=400)
    if len(r["players"]) >= 4:
        return JSONResponse({"error": "الغرفة ممتلئة"}, status_code=400)
    r["players"].append(new_player(d["user"], d.get("name")))
    return {"ok": True}

@app.post("/api/start")
async def start(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if not r or r["host"] != d["user"]:
        return JSONResponse({"error": "بس المضيف يبدأ"}, status_code=403)
    if len(r["players"]) < 2:
        return JSONResponse({"error": "تحتاج لاعبين على الأقل"}, status_code=400)
    for i, p in enumerate(r["players"]):
        p["team"] = i % 2
        p["score"] = 0
        p["rounds"] = 0
    r["team_scores"] = [0, 0]
    r["match_winner"] = ""
    r["round"] = 1
    r["started"] = True
    deal(r, first=True)
    return {"ok": True}

@app.post("/api/next")
async def next_round(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if r and r["round_over"] and not r["match_winner"]:
        r["round"] += 1
        deal(r, first=False, starter=r["next_starter"])
    return {"ok": True}

@app.post("/api/restart")
async def restart(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if r:
        for p in r["players"]:
            p["score"] = 0
            p["rounds"] = 0
        r["team_scores"] = [0, 0]
        r["match_winner"] = ""
        r["round"] = 1
        deal(r, first=True)
    return {"ok": True}

@app.post("/api/play")
async def play(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    idx = next((i for i, p in enumerate(r["players"]) if p["id"] == d["user"]), -1)
    if idx != r["turn"] or r["round_over"]:
        return JSONResponse({"error": "مو دورك"}, status_code=400)
    err = do_play(r, idx, list(d["tile"]), d.get("side", "R"))
    if err:
        return JSONResponse({"error": err}, status_code=400)
    return {"ok": True}

@app.post("/api/draw")
async def draw(req: Request):
    d = await req.json()
    r = rooms.get(d["room"])
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    idx = next((i for i, p in enumerate(r["players"]) if p["id"] == d["user"]), -1)
    if idx != r["turn"] or r["round_over"]:
        return JSONResponse({"error": "مو دورك"}, status_code=400)
    do_draw(r, idx)
    return {"ok": True}

@app.get("/api/state")
def state(room: str, user: int):
    r = rooms.get(room)
    if not r:
        return JSONResponse({"error": "الغرفة غير موجودة"}, status_code=404)
    timeout(r)
    me = next((p for p in r["players"] if p["id"] == user), None)
    return {
        "room": room, "host": r["host"], "started": r["started"],
        "players": [{"id": p["id"], "name": p["name"], "score": p["score"],
                     "rounds": p["rounds"], "team": p["team"],
                     "count": len(p["hand"]), "turn": i == r["turn"]}
                    for i, p in enumerate(r["players"])],
        "hand": me["hand"] if me else [],
        "board": r["board"], "boneyard": len(r["boneyard"]),
        "my_turn": bool(me) and r["players"][r["turn"]]["id"] == user and r["started"],
        "seconds": max(0, int(r["deadline"] - time.time())) if r["started"] else 0,
        "round": r["round"], "round_over": r["round_over"],
        "results": r["results"], "message": r["message"],
        "match_winner": r["match_winner"], "first_round": r["first_round"],
        "share": f"{DOMAIN}/game?room={room}"
    }

@app.post("/webhook")
async def webhook(req: Request):
    d = await req.json()
    msg = d.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if chat and (msg.get("text") or "").startswith("/start"):
        payload = {"chat_id": chat, "text": "أهلاً بك في الدومينو، اضغط الزر وابدأ اللعب",
                   "reply_markup": {"inline_keyboard": [[
                       {"text": "العب الدومينو", "web_app": {"url": DOMAIN + "/game"}}]]}}
        rq = urllib.request.Request(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        urllib.request.urlopen(rq, timeout=10)
    return {"ok": True}

@app.on_event("startup")
def setup():
    if TOKEN:
        try:
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{TOKEN}/setWebhook?url={DOMAIN}/webhook",
                timeout=10)
        except Exception:
            pass
