#!/usr/bin/env python3
"""Broadcast-style Hooshball graphics. All image typography is English LTR."""
from __future__ import annotations
import io, re, textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

W=1080
NAVY="#071522"; PANEL="#102538"; PANEL2="#18364A"
WHITE="#F4F7FA"; MUTED="#9CB0BF"; LIME="#B8F35A"; GOLD="#F4C66A"; LINE="#29465B"

def _font(size,bold=False):
    name="DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for root in (Path("/usr/share/fonts/truetype/dejavu"),Path("/usr/local/share/fonts")):
        p=root/name
        if p.is_file(): return ImageFont.truetype(str(p),size)
    raise RuntimeError("DejaVu Sans font not found")

def _base(height,tag):
    im=Image.new("RGB",(W,height),NAVY); d=ImageDraw.Draw(im)
    d.polygon([(700,0),(W,0),(W,height),(930,height)],fill="#0B2030")
    for x in range(70,W,72): d.line((x,0,x,height),fill="#0D2637",width=1)
    d.rectangle((0,0,14,height),fill=LIME)
    d.text((72,54),"HOOSHBALL  /  FOOTBALL",font=_font(23,True),fill=MUTED)
    d.text((W-72,54),tag.upper(),font=_font(21,True),fill=LIME,anchor="ra")
    d.line((72,100,W-72,100),fill=LINE,width=2)
    return im,d

def _txt(d,xy,s,size=30,color=WHITE,bold=False,anchor="la"):
    d.text(xy,str(s),font=_font(size,bold),fill=color,anchor=anchor)

def _footer(d,y):
    d.line((72,y,W-72,y),fill=LINE,width=2)
    _txt(d,(72,y+32),"T.ME/HOOSHBALL",19,MUTED,True)

def _logo(im,raw,box):
    if not raw:return
    try:
        p=Image.open(io.BytesIO(raw)).convert("RGBA")
        p.thumbnail((box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS)
        layer=Image.new("RGBA",(box[2]-box[0],box[3]-box[1]),(255,255,255,0))
        layer.alpha_composite(p,((layer.width-p.width)//2,(layer.height-p.height)//2))
        im.paste(layer,(box[0],box[1]),layer)
    except Exception: pass

def _portrait(im,raw,box):
    """Place the complete standard portrait without cropping or stretching it."""
    if not raw:return
    try:
        x0,y0,x1,y1=box
        width,height=x1-x0,y1-y0
        # A quiet panel fills unused space; the original photo (including its
        # photographic background) is contained intact inside the frame.
        ImageDraw.Draw(im).rounded_rectangle(box,radius=20,fill=PANEL)
        p=Image.open(io.BytesIO(raw)).convert("RGBA")
        p=ImageOps.contain(p,(width,height),method=Image.Resampling.LANCZOS)
        x=x0+(width-p.width)//2
        y=y0+(height-p.height)//2
        mask=Image.new("L",p.size,0)
        ImageDraw.Draw(mask).rounded_rectangle((0,0,p.width,p.height),radius=12,fill=255)
        im.paste(p,(x,y),mask)
    except Exception:
        # A missing or malformed optional portrait must never break the card.
        pass

def _save(im):
    out=io.BytesIO(); im.save(out,"PNG",optimize=True); return out.getvalue()

def _clean(s): return re.sub(r"<[^>]+>","",str(s)).replace("&amp;","&").strip()

def match_card(home,away,competition,kickoff,score,lineup,home_logo=None,away_logo=None,league_logo=None):
    lines=[]
    for ln in _clean(lineup).splitlines(): lines.extend(textwrap.wrap(ln,48) or [""])
    height=max(1450,1000+len(lines)*40)
    im,d=_base(height,"MATCHDAY  /  OFFICIAL LINEUPS")
    _logo(im,home_logo,(100,165,300,365)); _logo(im,away_logo,(780,165,980,365))
    _logo(im,league_logo,(485,145,595,255)); d=ImageDraw.Draw(im)
    _txt(d,(205,395),home,34,WHITE,True,"mm"); _txt(d,(875,395),away,34,WHITE,True,"mm")
    _txt(d,(540,245),"VS",27,MUTED,True,"mm")
    d.rounded_rectangle((350,445,730,555),radius=22,fill=PANEL2,outline=LIME,width=2)
    _txt(d,(540,500),score,56,LIME,True,"mm")
    _txt(d,(72,620),competition,27,MUTED,True)
    _txt(d,(72,665),kickoff,22,WHITE)
    _txt(d,(72,735),"TEAM SHEETS",27,LIME,True)
    y=795
    for line in lines:
        if y>height-160: break
        head=line.startswith("LINEUP") or line.startswith("SUBSTITUTES") or line.startswith(home) or line.startswith(away)
        _txt(d,(82,y),line,23,LIME if head else MUTED,head); y+=39
    _footer(d,height-90); return _save(im)

def goal_card(home,away,team,player,assist,minute,score,home_logo=None,away_logo=None,player_photo=None):
    im,d=_base(1020,"THE MOMENT  /  GOAL")
    _txt(d,(72,150),minute,34,GOLD,True)
    _portrait(im,player_photo,(365,205,715,625)); d=ImageDraw.Draw(im)
    _txt(d,(540,665),player or "Unknown scorer",38,WHITE,True,"mm")
    if assist:_txt(d,(540,710),"ASSIST  /  "+assist,21,MUTED,False,"mm")
    d.rounded_rectangle((72,755,1008,890),radius=24,fill=PANEL,outline=LINE,width=2)
    _logo(im,home_logo,(95,775,190,870)); _logo(im,away_logo,(890,775,985,870)); d=ImageDraw.Draw(im)
    _txt(d,(540,790),"GOAL  •  "+team.upper(),20,LIME,True,"mm")
    _txt(d,(540,850),home+"   "+score+"   "+away,29,WHITE,True,"mm")
    _footer(d,930); return _save(im)

def result_card(home,away,competition,score,home_logo=None,away_logo=None,league_logo=None):
    im,d=_base(900,"FULL TIME  /  RESULT")
    _logo(im,league_logo,(485,140,595,250)); _logo(im,home_logo,(120,285,350,515)); _logo(im,away_logo,(730,285,960,515)); d=ImageDraw.Draw(im)
    _txt(d,(235,560),home,33,WHITE,True,"mm"); _txt(d,(845,560),away,33,WHITE,True,"mm")
    d.rounded_rectangle((365,345,715,495),radius=24,fill=PANEL2,outline=LIME,width=2)
    _txt(d,(540,420),score,75,LIME,True,"mm")
    _txt(d,(540,660),competition,25,MUTED,False,"mm")
    _txt(d,(540,730),"FINAL SCORE",24,WHITE,True,"mm")
    _footer(d,800); return _save(im)

def _parse_stats(message):
    rows=[]
    for line in _clean(message).splitlines():
        m=re.match(r"\s*([^:]+):\s*([\d.,%]+)\s*\|\s*([\d.,%]+)",line)
        if m: rows.append((m.group(1).strip(),m.group(2),m.group(3)))
    return rows

def stats_card(home,away,stats_message,home_logo=None,away_logo=None):
    rows=_parse_stats(stats_message); height=max(900,340+len(rows)*105)
    im,d=_base(height,"MATCH CENTRE  /  TEAM DATA")
    _logo(im,home_logo,(80,130,155,205)); _logo(im,away_logo,(925,130,1000,205)); d=ImageDraw.Draw(im)
    _txt(d,(175,168),home,24,WHITE,True,"lm"); _txt(d,(905,168),away,24,WHITE,True,"rm")
    y=255
    for label,a,b in rows:
        try: av=float(a.rstrip("%")); bv=float(b.rstrip("%"))
        except ValueError: continue
        mid=72+936*(av/max(av+bv,0.001))
        _txt(d,(72,y),label.upper(),19,MUTED,True)
        _txt(d,(72,y+37),a,27,WHITE,True); _txt(d,(1008,y+37),b,27,WHITE,True,"ra")
        d.rounded_rectangle((72,y+58,1008,y+76),radius=9,fill="#294252")
        d.rounded_rectangle((72,y+58,mid,y+76),radius=9,fill=LIME)
        d.rounded_rectangle((mid,y+58,1008,y+76),radius=9,fill="#4D86B5")
        y+=105
    if not rows:_txt(d,(72,330),"No comparable team statistics were returned.",24,MUTED)
    _footer(d,height-75); return _save(im)

def _rating_rows(players):
    ordered=sorted(players,key=lambda p:(-p["rating"],p["name"]))
    cutoff=ordered[min(2,len(ordered)-1)]["rating"] if ordered else None
    selected=[p for p in ordered if cutoff is not None and p["rating"]>=cutoff-1e-6]
    return [{**p,"rank":1+sum(o["rating"]>p["rating"]+1e-6 for o in selected)} for p in selected]

def top_players_card(home,away,home_players,away_players,home_logo=None,away_logo=None,player_photos=None):
    groups=[(home,_rating_rows(home_players),home_logo),(away,_rating_rows(away_players),away_logo)]
    count=sum(len(g[1]) for g in groups); height=max(980,330+count*110+120)
    im,d=_base(height,"PLAYER INDEX  /  RATINGS"); y=145
    for team,players,logo in groups:
        _logo(im,logo,(75,y,145,y+70)); d=ImageDraw.Draw(im)
        _txt(d,(165,y+35),team,28,LIME,True,"lm"); y+=95
        if not players:
            _txt(d,(105,y+25),"Player ratings unavailable",22,MUTED); y+=70; continue
        for p in players:
            d.rounded_rectangle((72,y,1008,y+92),radius=18,fill=PANEL,outline=LINE,width=1)
            _portrait(im,(player_photos or {}).get(p["name"]),(88,y+8,158,y+84)); d=ImageDraw.Draw(im)
            _txt(d,(185,y+46),p["name"],24,WHITE,True,"lm")
            _txt(d,(850,y+46),"#"+str(p["rank"]),22,MUTED,True,"rm")
            _txt(d,(970,y+46),f'{p["rating"]:.2f}',29,GOLD,True,"rm")
            y+=105
        y+=20
    _footer(d,height-70); return _save(im)
