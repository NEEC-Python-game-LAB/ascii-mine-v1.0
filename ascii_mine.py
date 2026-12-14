"""ASCII MINE v1.0.2 - terminal mining game, Python 3 standard library only."""
import argparse
import json
import math
import os
import random
import secrets
import shutil
import sqlite3
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from mine_locale import LOCALES, SETTINGS, Language, LanguageMenu, Text, clip, display_width

WIDTH = 48
TITLE = 'ASCII MINE v1.0.2'
CHUNK = 32
LIMIT = 300
MODES = ("attack", "long", "endless")
LIMITS = {"attack": 300, "long": 600, "endless": None}
MODE_NAMES = {mode: f'mode_{mode}' for mode in MODES}
SCORES = Path(__file__).with_name("ascii_mine_scores.db")
GIVEUP_PENALTY_PER_DEPTH = 1.2
START_CASH = 100
START_BAG = {'H': 12}
LIGHTS = (('torch', 2, 0), ('lantern', 4, 100), ('flashlight', 8, 500))
BAGS = ((30, 0), (45, 500), (60, 2000))
SAVE = Path(__file__).with_name('ascii_mine_v04_save.json')
VALUES = {'o': 12, '$': 65, '*': 240, 'E': 150, 'S': 180, 'R': 320}
DIG_TIME = {'#': .12, '%': .32, 'o': .22, '$': .30, '*': .42, 'E': .38, 'S': .40, 'R': .48}
SOLID = set(DIG_TIME) | {'|'}
ITEMS = ('H', *sorted(VALUES, key=VALUES.get, reverse=True))
ITEM_NAMES = dict(zip('Ho$*ESR', ('item_ladder', 'item_iron', 'item_gold',
                                 'item_diamond', 'item_emerald', 'item_sapphire',
                                 'item_ruby')))
DEATH_NAMES = {'LAVA': 'lava', 'FATAL FALL': 'fatal_fall'}
DIR = {'U': (0,-1), 'D': (0,1), 'L': (-1,0), 'R': (1,0)}
RESET = '\x1b[0m'

# Ore veins are a bonus on top of the existing individual ore distribution.
# ore: (minimum depth, attempts per chunk, shallow/deep chance per attempt,
#       shallow/deep size range). First chunk = depths 1-32.
VEIN_RULES = {
    'o': (1,  2, .35, .65, (2, 4), (3, 7)),
    '$': (1,  2, .16, .45, (2, 3), (3, 6)),
    'E': (8,  1, .10, .30, (2, 3), (2, 5)),
    'S': (16, 1, .08, .25, (2, 3), (2, 5)),
    '*': (13, 1, .07, .22, (2, 3), (2, 4)),
    'R': (31, 1, .02, .12, (2, 2), (2, 4)),
}
VEIN_HOST = {'#', '%'}



class World:
    def __init__(self, seed):
        self.seed = seed
        self.chunks = {}
        self.seen = set()
        self.remains = {}

    def chunk(self, index):
        if index in self.chunks:
            return self.chunks[index]
        rng = random.Random(f'{self.seed}:{index}')
        rows = []
        for local_y in range(CHUNK):
            y = index * CHUNK + local_y + 1
            rock = min(.72, .07 + y / 360)
            gold = min(.09, .008 + y / 1800)
            gem = min(.045, max(0, y-12) / 2600)
            emerald = min(.018, max(0, y-7) / 4200)
            sapphire = min(.015, max(0, y-15) / 4800)
            ruby = min(.009, max(0, y-30) / 6500)
            row = ['|']
            for x in range(1, WIDTH-1):
                p = rng.random()
                row.append('R' if p < ruby else 'S' if p < ruby+sapphire else
                           'E' if p < ruby+sapphire+emerald else
                           '*' if p < ruby+sapphire+emerald+gem else
                           '$' if p < ruby+sapphire+emerald+gem+gold else
                           'o' if p < ruby+sapphire+emerald+gem+gold+.09 else
                           '%' if p < ruby+sapphire+emerald+gem+gold+.09+rock else '#')
            rows.append(row+['|'])
        # Elliptical natural caves, some containing a lava pool or abandoned gear.
        for _ in range(3 if index else 2):
            cx, cy = rng.randrange(6, WIDTH-6), rng.randrange(7, CHUNK-4)
            rx, ry = rng.randrange(3, 7), rng.randrange(2, 5)
            if index == 0 and cy < 12:
                cy = 12
            cells = []
            for ly in range(max(0,cy-ry), min(CHUNK,cy+ry+1)):
                for x in range(max(1,cx-rx), min(WIDTH-1,cx+rx+1)):
                    if ((x-cx)/rx)**2 + ((ly-cy)/ry)**2 < 1:
                        rows[ly][x] = ' '
                        cells.append((x,ly))
            if cells and index >= 1 and rng.random() < .55:
                bottom = max(ly for x,ly in cells)
                for x,ly in cells:
                    if ly >= bottom-1:
                        rows[ly][x] = '~'
            elif cells and rng.random() < .55:
                floor = [(x,ly) for x,ly in cells if ly+1 < CHUNK and rows[ly+1][x] in SOLID]
                if floor:
                    x,ly = rng.choice(floor)
                    self.remains[(x,index*CHUNK+ly+1)] = Counter({'H':rng.randint(2,6),'o':rng.randint(1,4)})
        # Separate RNG: adding veins does not change the original caves,
        # lava, individual ore positions or abandoned gear for a given seed.
        self.add_veins(rows, index)
        self.chunks[index] = rows
        return rows

    def add_veins(self, rows, index):
        """Grow small, connected ore deposits without replacing other ores."""
        rng = random.Random(f'{self.seed}:{index}:veins:v1')
        shallow = index == 0
        placed = []
        for ore, (minimum, attempts, p_shallow, p_deep, s_shallow, s_deep) in VEIN_RULES.items():
            chance = p_shallow if shallow else p_deep
            size_range = s_shallow if shallow else s_deep
            for _ in range(attempts):
                if rng.random() >= chance:
                    continue
                target = rng.randint(*size_range)
                # Try several anchors; a cave or a chunk edge may limit growth.
                for _retry in range(12):
                    lo = max(0, minimum - index * CHUNK - 1)
                    if lo >= CHUNK:
                        break
                    x, y = rng.randrange(1, WIDTH-1), rng.randrange(lo, CHUNK)
                    if rows[y][x] not in VEIN_HOST:
                        continue
                    cells = {(x, y)}
                    while len(cells) < target:
                        frontier = {(a+dx, b+dy) for a,b in cells for dx,dy in DIR.values()
                                    if 1 <= a+dx < WIDTH-1 and lo <= b+dy < CHUNK
                                    and (a+dx,b+dy) not in cells
                                    and rows[b+dy][a+dx] in VEIN_HOST}
                        if not frontier:
                            break
                        # Sorting keeps the same seed reproducible across runs.
                        cells.add(rng.choice(sorted(frontier)))
                    if len(cells) != target:
                        continue
                    for a,b in cells:
                        rows[b][a] = ore
                    placed.append((ore, tuple(sorted(cells))))
                    break
        return placed

    def get(self, x, y):
        if not 0 < x < WIDTH-1 or y < 0:
            return '|'
        if y == 0:
            return ' '
        n, r = divmod(y-1, CHUNK)
        return self.chunk(n)[r][x]

    def put(self, x, y, tile):
        if not 0 < x < WIDTH-1 or y < 1:
            return False
        n,r = divmod(y-1, CHUNK)
        self.chunk(n)[r][x] = tile
        return True

    def reveal(self, x, y, radius=2):
        for a in range(max(1,x-radius), min(WIDTH-1,x+radius+1)):
            for b in range(max(1,y-radius), y+radius+1):
                if (a-x)**2+(b-y)**2 <= radius**2:
                    self.seen.add((a,b))


class Game:
    def __init__(self, seed, mode='attack', language=None):
        self.language = language if language is not None else Language()
        self.world = World(seed)
        self.mode = mode
        self.score_saved = False
        self.x, self.y = WIDTH//2, 0
        self.face = 1
        self.bag = Counter(START_BAG)
        self.cash = START_CASH
        self.light_level = 0
        self.bag_level = 0
        self.hp = 100
        self.depth = 0
        self.deaths = 0
        self.fall = 0
        self.jump_until = 0.0
        self.build_mode = False
        self.giveup_pending = False
        self.next_action = 0.0
        self.next_gravity = 0.0
        self.started = None
        self.elapsed_before = 0.0
        self.finished = None
        self.message = Text('ready')
        self.world.reveal(self.x,self.y,LIGHTS[self.light_level][1])

    @property
    def message(self):
        return self._message.render(self.language) if isinstance(self._message, Text) else self._message

    @message.setter
    def message(self, message):
        self._message = message

    @property
    def capacity(self): return BAGS[self.bag_level][0]
    @property
    def used(self): return sum(self.bag.values())
    @property
    def cargo(self): return sum(self.bag[k]*v for k,v in VALUES.items())
    def elapsed(self, now):
        if self.started is None: return self.elapsed_before
        return self.elapsed_before + (self.finished if self.finished is not None else now) - self.started
    def active(self): return self.started is not None and self.finished is None
    def start(self, now):
        if self.started is None:
            self.started = now
            self.next_gravity = now + .20
            self.message = Text('started')
    def update_time(self, now):
        limit = LIMITS[self.mode]
        if self.active() and limit is not None and self.elapsed(now) >= limit:
            self.finished = self.started + limit-self.elapsed_before
            self.giveup_pending = False
            self.message = Text('time_up')
    def arrive(self, now):
        self.depth = max(self.depth,self.y)
        tile = self.world.get(self.x,self.y)
        if tile == '~':
            self.die('LAVA', now)
            return
        if self.y == 0:
            self.giveup_pending = False
            self.fall = 0
            if self.cargo:
                amount = self.cargo
                self.cash += amount
                for k in VALUES: self.bag.pop(k,None)
                self.message = Text('sold', amount=amount)
        self.world.reveal(self.x,self.y,LIGHTS[self.light_level][1])
    def die(self, reason, now):
        self.giveup_pending = False
        if self.y > 0 and self.used:
            pos = (self.x,self.y)
            self.world.remains.setdefault(pos,Counter()).update(self.bag)
        self.bag.clear()
        self.x,self.y = WIDTH//2,0
        self.hp=100
        self.fall=0
        self.jump_until=0.0
        self.build_mode=False
        self.deaths+=1
        self.next_action=now+.35
        self.next_gravity=now+.2
        self.message=Text('death', reason=Text(DEATH_NAMES[reason]) if reason in DEATH_NAMES else reason)
    def give_up(self, now):
        """Emergency return: lose ore, keep equipment, pay a depth-based time cost."""
        if not self.active() or self.y <= 0:
            return
        penalty = self.y * GIVEUP_PENALTY_PER_DEPTH
        self.giveup_pending = False
        # Do not call die(): it creates a recoverable stash and restores HP.
        for k in VALUES:
            self.bag.pop(k, None)
        self.elapsed_before += penalty
        self.x, self.y = WIDTH//2, 0
        self.fall = 0
        self.jump_until = 0.0
        self.build_mode = False
        self.next_action = now + .35
        self.next_gravity = now + .20
        self.arrive(now)
        self.message = Text('gave_up', penalty=penalty)
        self.update_time(now)

    def supported(self):
        # A ladder supports a miner both on its rungs and at its top.
        # This lets the miner stop one cell above the top rung and dig sideways.
        here = self.world.get(self.x, self.y)
        below = self.world.get(self.x, self.y + 1)
        return self.y == 0 or here in ('H', '=') or below in SOLID or below == 'H'
    def land(self, now):
        damage=100 if self.fall>=5 else {3:20, 4:50}.get(self.fall,0)
        self.fall=0
        if damage:
            self.hp-=damage
            if self.hp<=0: self.die('FATAL FALL',now)
            else: self.message=Text('fall_damage', damage=damage)
    def gravity(self, now):
        if not self.active(): return
        if self.supported():
            self.jump_until=0.0
            if self.fall: self.land(now)
            self.next_gravity=now+.20
        elif now >= max(self.next_gravity, self.jump_until):
            self.y+=1
            self.fall+=1
            self.next_gravity=now+.13
            self.arrive(now)
            if self.fall and self.supported(): self.land(now)
    def move(self, key, now):
        dx,dy=DIR[key]
        if dx: self.face=dx
        x,y=self.x+dx,self.y+dy
        tile=self.world.get(x,y)
        here=self.world.get(self.x,self.y)
        if tile=='|': return
        if dy<0:
            if tile in SOLID: return
            if not (here=='H' or tile=='H'):
                self.message=Text('climb')
                return
        if tile in VALUES and self.used>=self.capacity:
            self.message=Text('bag_full_action')
            return
        if tile in DIG_TIME:
            self.world.put(x,y,' ')
            if tile in VALUES: self.bag[tile]+=1
            self.next_action=now+DIG_TIME[tile]
        else: self.next_action=now+.085
        self.x,self.y=x,y
        # Deliberate descent is controlled only if entering/leaving a ladder;
        # once unsupported, the gravity timer takes over.
        if dy>0:
            self.jump_until=0.0
            if here!='H' and (self.fall or not self.supported()): self.fall+=1
        if self.supported(): self.jump_until=0.0
        self.arrive(now)
        if self.fall and self.supported(): self.land(now)
    def jump(self, now):
        # Ladder tops count as support, so spaced ladders are a valid route.
        # A jump can excavate the overhead tile, but never the map boundary.
        if self.fall or now < self.jump_until or not self.supported():
            return
        if self.y <= 0:
            self.message=Text('jump_blocked'); return
        tile = self.world.get(self.x, self.y-1)
        digging = tile in DIG_TIME
        if not digging and tile not in (' ', 'H', '='):
            self.message=Text('jump_blocked'); return
        if tile in VALUES and self.used >= self.capacity:
            self.message=Text('bag_full_action'); return
        if digging:
            self.world.put(self.x, self.y-1, ' ')
            if tile in VALUES: self.bag[tile] += 1
        self.y -= 1
        # Preserve the full lateral-movement window after the digging cooldown.
        delay = DIG_TIME[tile] if digging else .085
        self.jump_until = now + delay + .70 if digging else now + .70
        self.next_gravity = self.jump_until
        self.next_action = now + delay
        self.message = Text('jump_dig') if digging else Text('jump')
        self.arrive(now)

    def build(self, key):
        # Explicit placement, independent of the last movement direction.
        x,y=self.x,self.y
        tile='H'
        if key in DIR:
            dx,dy=DIR[key]; x+=dx; y+=dy
            if dx: tile='='
        elif key=='j': y+=1  # legacy shortcut
        elif key=='f': x+=self.face; tile='='  # legacy shortcut
        if not self.bag['H']:
            self.message=Text('no_ladders'); return False
        if y<=0 or self.world.get(x,y)!=' ':
            self.message=Text('build_blocked'); return False
        self.world.put(x,y,tile)
        self.bag['H']-=1
        self.message=Text('ladder_placed') if tile=='H' else Text('walkway_placed')
        return True
    def recover(self):
        tile=self.world.get(self.x,self.y)
        if tile not in ('H','='):
            self.message=Text('recover_blocked'); return
        if self.used>=self.capacity:
            self.message=Text('bag_full'); return
        self.world.put(self.x,self.y,' ')
        self.bag['H']+=1
        self.message=Text('recovered')
    def loot(self):
        positions=[(self.x,self.y)]+[(self.x+dx,self.y+dy) for dx,dy in DIR.values()]
        moved=0
        for p in positions:
            if p not in self.world.remains: continue
            if self.world.get(*p) in SOLID: continue
            stash=self.world.remains[p]
            for k in ITEMS:
                n=min(stash[k],self.capacity-self.used)
                if n:
                    self.bag[k]+=n; stash[k]-=n; moved+=n
            if not sum(stash.values()): del self.world.remains[p]
        self.message=Text('looted', moved=moved) if moved else Text('no_loot')
    def shop(self,key):
        if self.y!=0: self.message=Text('shop_surface'); return
        if key=='3':
            if self.hp==100: self.message=Text('hp_full'); return
            if self.cash<20: self.message=Text('cash_low'); return
            self.cash-=20; self.hp=min(100,self.hp+40); self.message=Text('healed'); return
        if key in ('2','4'):
            light = key=='2'
            level = self.light_level if light else self.bag_level
            options = LIGHTS if light else BAGS
            if level>=len(options)-1: self.message=Text('upgrade_max'); return
            price=options[level+1][-1]
            if self.cash<price: self.message=Text('need_cash', price=price); return
            self.cash-=price
            if light:
                self.light_level+=1
                self.world.reveal(self.x,self.y,LIGHTS[self.light_level][1])
                self.message=Text('light_upgraded', light=Text(LIGHTS[self.light_level][0]))
            else:
                self.bag_level+=1; self.message=Text('bag_upgraded', capacity=self.capacity)
            return
        item,price,n='H',4,5
        n=min(n,self.capacity-self.used,self.cash//price)
        if not n: self.message=Text('buy_blocked'); return
        self.cash-=n*price; self.bag[item]+=n; self.message=Text('bought', n=n, item=Text(ITEM_NAMES[item]), cost=n*price)
    def action(self,key,now):
        if not self.active(): return
        if self.giveup_pending:
            if key == 'y':
                self.give_up(now)
            elif key == 'n':
                self.giveup_pending = False
                self.message = Text('giveup_cancel')
            return
        if now<self.next_action: return
        if key == 'b':
            if self.y > 0:
                self.build_mode = False
                self.giveup_pending = True
                self.message = Text('giveup_prompt')
            else:
                self.message = Text('at_surface')
            return
        if self.build_mode:
            if key in DIR or key=='h':
                if self.build(key): self.build_mode=False
                self.next_action=now+.10
                return
            if key=='c':
                self.build_mode=False; self.message=Text('build_cancel'); return
            # Other actions leave placement mode rather than silently placing.
            self.build_mode=False
        if key in DIR: self.move(key,now); return
        if key=='h':
            self.build_mode=True
            self.message=Text('build_prompt')
            return
        elif key in ('j','f'): self.build(key)
        elif key=='e': self.recover()
        elif key=='g': self.loot(); self.arrive(now)
        elif key==' ': self.jump(now); return
        elif key in ('1','2','3','4'): self.shop(key)
        elif key=='x':
            if self.bag['o']>0: self.bag['o']-=1; self.message=Text('discard_iron')
            elif self.bag['H']>0: self.bag['H']-=1; self.message=Text('discard_ladder')
            else:
                item=next((k for k in sorted(VALUES,key=VALUES.get) if self.bag[k]),None)
                if item: self.bag[item]-=1; self.message=Text('discard_item', item=Text(ITEM_NAMES[item]))
                else: self.message=Text('nothing_to_discard')
        else: return
        self.next_action=now+.10
    def save(self,path,now):
        if self.mode!='endless': raise ValueError(self.language.translate('save_endless'))
        w=self.world
        data={'version':3,'light_level':self.light_level,'bag_level':self.bag_level,'seed':w.seed,'chunks':w.chunks,'seen':list(w.seen),
              'remains':[[*p,dict(v)] for p,v in w.remains.items()], 'x':self.x,'y':self.y,'face':self.face,
              'bag':dict(self.bag),'cash':self.cash,'hp':self.hp,'depth':self.depth,'deaths':self.deaths,
              'fall':self.fall,'elapsed':self.elapsed(now)}
        temp=path.with_suffix(path.suffix+'.tmp')
        temp.write_text(json.dumps(data,separators=(',',':')),encoding='utf-8'); temp.replace(path)
    @classmethod
    def load(cls,path,language=None):
        d=json.loads(path.read_text(encoding='utf-8'))
        language = language if language is not None else Language()
        if d['version']!=3: raise ValueError(language.translate('save_version'))
        g=cls(d['seed'],'endless',language); w=g.world
        w.chunks={int(k):v for k,v in d['chunks'].items()}
        w.seen={tuple(p) for p in d['seen']}
        w.remains={(x,y):Counter(v) for x,y,v in d['remains']}
        for k in ('x','y','face','cash','hp','depth','deaths','fall','light_level','bag_level'): setattr(g,k,d[k])
        g.bag=Counter(d['bag']); g.elapsed_before=d['elapsed']; g.message=Text('loaded')
        return g


COLORS = {'#':(94,52),'%':(90,236),'o':(97,52),'$':(93,52),'*':(96,236),'E':(92,236),'S':(94,236),'R':(91,236),
          'H':(93,233),'=':(93,233),'~':(91,52),'X':(97,233),'!':(93,233),'@':(30,220),'&':(30,51),'?':(90,233),'|':(90,235),' ':(37,233),'.':(92,22)}
# Use 256-color backgrounds, standard bright foregrounds.
def paint(ch,color):
    if not color: return ch
    fg,bg=COLORS[ch]
    return f'\x1b[{fg};48;5;{bg}m{ch}{RESET}'


def format_clock(seconds, remaining=False):
    total = max(0, math.ceil(seconds) if remaining else int(seconds))
    minutes, seconds = divmod(total, 60)
    return f'{minutes:02d}:{seconds:02d}'


def menu_lines(g):
    tr = g.language.translate
    if g.finished is not None:
        return [tr('menu_finished')]
    if not g.active():
        return [tr('menu_ready')]
    common = tr('menu_common')
    if g.mode == 'endless':
        common += '   ' + tr('menu_save')
    if g.giveup_pending:
        penalty = g.y * GIVEUP_PENALTY_PER_DEPTH
        return [tr('menu_giveup', depth=g.y, penalty=penalty),
                tr('menu_giveup_loss', cargo=g.cargo), tr('menu_giveup_keys')]
    if g.build_mode:
        return [tr('menu_build'), tr('menu_build_keys'), common]
    if g.y == 0:
        light = tr('light_max')
        if g.light_level < len(LIGHTS) - 1:
            name, _, price = LIGHTS[g.light_level + 1]
            light = tr('menu_light', light=Text(name), price=price)
        bag = tr('bag_max')
        if g.bag_level < len(BAGS) - 1:
            capacity, price = BAGS[g.bag_level + 1]
            bag = tr('menu_bag', capacity=capacity, price=price)
        return [tr('menu_surface'), tr('menu_shop'), f'{light}   {bag}', common]
    return [tr('menu_underground'), tr('menu_tools'), common]


# Countdown palette: yellow first, then orange and red near time-up.
# RGB is interpolated between the remaining-second control points.
HUD_COLORS = (
    (0, (220, 25, 25)), (5, (240, 65, 10)),
    (10, (255, 135, 0)), (15, (255, 195, 0)),
    (25, (255, 220, 0)), (30, (240, 210, 0)),
    (45, (145, 125, 0)), (60, (50, 46, 15)),
)


def hud_style(g, now):
    limit = LIMITS[g.mode]
    if limit is None or g.started is None:
        return ''
    remaining = max(0, min(limit, math.ceil(limit - g.elapsed(now))))
    if remaining > 60:
        return ''
    for (lo, a), (hi, b) in zip(HUD_COLORS, HUD_COLORS[1:]):
        if remaining <= hi:
            ratio = (remaining - lo) / (hi - lo)
            r, green, blue = (round(x + (y - x) * ratio)
                              for x, y in zip(a, b))
            break
    # Choose black or white text for contrast against the background.
    def linear(c):
        c /= 255
        return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
    luminance = .2126 * linear(r) + .7152 * linear(green) + .0722 * linear(blue)
    fg = 30 if luminance > .179 else 97
    return f'\x1b[{fg};48;2;{r};{green};{blue}m'


def render(g,now,cols=80,rows=30,color=True):
    w = g.world
    tr = g.language.translate
    limit = LIMITS[g.mode]
    clock = (tr('clock_left', clock=format_clock(limit-g.elapsed(now), remaining=True))
             if limit is not None else tr('clock_elapsed', clock=format_clock(g.elapsed(now))))
    lines = [f"{TITLE} | {tr(MODE_NAMES[g.mode])} | {clock}",
             tr('hud_cash', cash=g.cash, cargo=g.cargo, hp=g.hp, used=g.used, capacity=g.capacity),
             tr('hud_depth', depth=g.y, max_depth=g.depth, deaths=g.deaths, seed=w.seed),
             tr('hud_items', ladder=g.bag['H'], iron=g.bag['o'], gold=g.bag['$'],
                diamond=g.bag['*'], emerald=g.bag['E'], sapphire=g.bag['S'], ruby=g.bag['R'],
                light=Text(LIGHTS[g.light_level][0]))]
    footer = menu_lines(g) + [g.message]
    # Keep the map area stable when switching between menus. Reserve one
    # terminal row to avoid automatic scrolling at the bottom edge.
    vh=min(21,max(1,rows-len(lines)-7))
    vw=min(WIDTH,max(1,cols-1))
    left=max(0,min(WIDTH-vw,g.x-vw//2)); top=max(0,g.y-vh//2)
    for y in range(top,top+vh):
        line=[]
        for x in range(left,left+vw):
            p=(x,y)
            if p==(g.x,g.y): ch='&' if g.build_mode else '@'
            elif x in (0,WIDTH-1): ch='|'
            elif y==0: ch='.'
            elif p not in w.seen: ch='?'
            else:
                ch=w.get(x,y)
                if p in w.remains and ch!='~': ch='X'
            line.append(paint(ch,color))
        lines.append(''.join(line))
    if g.finished is not None:
        footer[-1] = tr('result', cash=g.cash, cargo=g.cargo)
        footer.append(tr('score_saved') if g.score_saved else g.message)
    lines += footer
    # Limit text by terminal cells and leave the colored map intact.
    for i in list(range(4))+list(range(4+vh,len(lines))):
        lines[i]=clip(lines[i], max(1, cols-1))
    # Apply ANSI only after clipping so escape sequences do not consume cells.
    style = hud_style(g, now) if color else ''
    if style:
        width = max(1, cols-1)
        for i in range(4):
            lines[i] = style + lines[i] + ' ' * max(0, width - display_width(lines[i])) + RESET
    return '\n'.join(lines)

@contextmanager
def terminal(language=None):
    tr = (language if language is not None else Language()).translate
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.windll.kernel32
        from ctypes import wintypes
        kernel.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = kernel.GetStdHandle(-11)
        mode = wintypes.DWORD()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            raise RuntimeError(tr('terminal_required'))
        if not kernel.SetConsoleMode(handle, mode.value | 0x0004):
            raise RuntimeError(tr('terminal_ansi'))
        try:
            yield
        finally:
            sys.stdout.write(RESET + '\x1b[?25h\n')
            sys.stdout.flush()
            kernel.SetConsoleMode(handle, mode.value)
    else:
        import termios
        import tty
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        try:
            yield
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            sys.stdout.write(RESET + '\x1b[?25h\n')
            sys.stdout.flush()


class Keyboard:
    def __init__(self): self.pending=b''
    def read(self):
        if os.name=='nt':
            import msvcrt
            if not msvcrt.kbhit(): return None
            key=msvcrt.getwch()
            if key in ('\x00','\xe0'): return {'H':'U','P':'D','K':'L','M':'R'}.get(msvcrt.getwch())
        else:
            import select
            fd=sys.stdin.fileno()
            if select.select([fd],[],[],0)[0]: self.pending+=os.read(fd,256)
            if not self.pending: return None
            if self.pending.startswith(b'\x1b'):
                if len(self.pending)<3: return None
                seq,self.pending=self.pending[:3],self.pending[3:]
                return {b'\x1b[A':'U',b'\x1b[B':'D',b'\x1b[D':'L',b'\x1b[C':'R'}.get(seq)
            key=chr(self.pending[0]); self.pending=self.pending[1:]
        key=key.lower()
        return {'w':'U','a':'L','s':'D','d':'R'}.get(key,key)


class ScoreStore:
    """Local SQLite leaderboard; a completed run is recorded once by the UI."""
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=1)
        try:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS scores (
                    id INTEGER PRIMARY KEY, mode TEXT NOT NULL,
                    seed INTEGER NOT NULL, cash INTEGER NOT NULL,
                    unsold INTEGER NOT NULL, depth INTEGER NOT NULL,
                    deaths INTEGER NOT NULL,
                    played_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )""")
                yield db
        finally:
            db.close()

    def record(self, g):
        if g.finished is None or LIMITS[g.mode] is None or g.score_saved:
            return False
        with self.connection() as db:
            db.execute("INSERT INTO scores(mode,seed,cash,unsold,depth,deaths) VALUES(?,?,?,?,?,?)",
                       (g.mode, g.world.seed, g.cash, g.cargo, g.depth, g.deaths))
        g.score_saved = True
        return True

    def top(self, mode, limit=10):
        if LIMITS[mode] is None:
            return []
        with self.connection() as db:
            return db.execute("""SELECT cash,depth,deaths,seed,unsold FROM scores
                WHERE mode=? ORDER BY cash DESC, deaths ASC, id ASC LIMIT ?""",
                (mode,limit)).fetchall()


def score_screen(store, mode, language=None):
    tr = (language if language is not None else Language()).translate
    labels = [tr(key) for key in ('rank', 'cash', 'depth', 'deaths', 'seed', 'unsold')]
    widths = [max(minimum, display_width(label))
              for minimum, label in zip((3, 10, 7, 7, 10, 10), labels)]
    entries = []
    detail = None
    try:
        entries = store.top(mode)
        if not entries:
            detail = tr('scores_empty')
    except (sqlite3.Error, OSError) as e:
        detail = tr('scores_read_failed', error=e)
    rows = [labels] + [[str(i), *map(str, entry)] for i, entry in enumerate(entries, 1)]
    widths = [max(width, *(display_width(row[i]) for row in rows))
              for i, width in enumerate(widths)]
    table = [' '.join(' ' * (width - display_width(value)) + value
                      for width, value in zip(widths, row)) for row in rows]
    lines = [f"{TITLE} | {tr('scores_title')} | {tr(MODE_NAMES[mode])}",
             '', table[0], '-' * display_width(table[0]), *table[1:]]
    if detail is not None:
        lines.append(detail)
    lines += ['', tr('scores_keys')]
    return '\n'.join(lines)


def fit_screen(frame, cols):
    return '\n'.join(clip(line, max(1, cols-1)) for line in frame.split('\n'))


def draw_frame(frame, previous):
    if frame != previous:
        sys.stdout.write('\x1b[H' + frame.replace('\n', '\x1b[K\n') + '\x1b[K\x1b[J')
        sys.stdout.flush()
    return frame


def main():
    language = Language(LOCALES, SETTINGS)
    tr = language.translate
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=MODES,default='attack')
    p.add_argument('--seed',type=int,default=None)
    p.add_argument('--load',action='store_true')
    p.add_argument('--save-file',type=Path,default=SAVE)
    p.add_argument('--preview',action='store_true')
    p.add_argument('--scores',action='store_true',help='Print timed-mode leaderboards')
    p.add_argument('--score-file',type=Path,default=SCORES)
    p.add_argument('--no-color',action='store_true')
    args=p.parse_args()
    store=ScoreStore(args.score_file)
    if args.scores:
        print(score_screen(store,'attack',language))
        print()
        print(score_screen(store,'long',language))
        return
    seed=args.seed if args.seed is not None else secrets.randbelow(999999)
    try: g=Game.load(args.save_file,language) if args.load else Game(seed,args.mode,language)
    except (OSError,ValueError,KeyError,TypeError) as e: p.error(tr('load_failed', error=e))
    if args.preview:
        print(render(g,0,color=False)); return
    if not sys.stdin.isatty() or not sys.stdout.isatty(): p.error(tr('terminal_required'))
    kb=Keyboard(); prev=None; ranking=None
    language_menu = None
    with terminal(language):
        sys.stdout.write('\x1b[2J\x1b[H\x1b[?25l')
        try:
            while True:
                now=time.monotonic(); g.update_time(now)
                if g.finished is not None and not g.score_saved and not getattr(g,'score_error',False):
                    try: store.record(g)
                    except (sqlite3.Error,OSError) as e:
                        g.message = Text('scores_write_failed', error=e)
                        # Do not hammer a locked/unwritable database every frame.
                        # A restart is still possible; the game result stays visible.
                        g.score_saved = False
                        if not getattr(g,'score_error',False): g.score_error=True
                key=kb.read()
                cols, rows = shutil.get_terminal_size((80,30))
                if key == 'l' and not g.active() and ranking is None and language_menu is None:
                    language_menu = LanguageMenu(language)
                    key = None
                if language_menu is not None:
                    if language_menu.handle(key):
                        language_menu = None
                        prev = None
                        key = None
                    else:
                        prev = draw_frame(fit_screen(language_menu.render(), cols), prev)
                        time.sleep(.025)
                        continue
                if ranking is not None:
                    if key=='q': break
                    if key in ('p',' '): ranking=None; prev=None
                    elif key in ('1','2'): ranking='attack' if key=='1' else 'long'
                    if ranking is not None:
                        frame=fit_screen(score_screen(store,ranking,language), cols) if key or prev is None else prev
                        prev = draw_frame(frame, prev)
                        time.sleep(.025)
                        continue
                    key=None
                if key=='p' and not g.active():
                    ranking=g.mode if g.mode!='endless' else 'attack'; prev=None
                    continue
                if g.giveup_pending:
                    if key: g.action(key,now)
                elif key=='q': break
                elif key=='r': g=Game(g.world.seed,g.mode,language)
                elif key=='n' and not g.active(): g=Game(secrets.randbelow(999999),g.mode,language)
                elif key=='m' and not g.active(): g=Game(g.world.seed,MODES[(MODES.index(g.mode)+1)%len(MODES)],language)
                elif key==' ':
                    if g.build_mode: g.build_mode=False; g.message=Text('build_cancel')
                    elif g.started is None: g.start(now)
                    else: g.action(key,now)
                elif key=='k':
                    try: g.save(args.save_file,now); g.message=Text('saved', file=args.save_file.name)
                    except ValueError: g.message=Text('save_endless')
                    except OSError as e: g.message=Text('save_failed', error=e)
                elif key: g.action(key,now)
                g.gravity(now)
                frame=render(g,now,cols,rows,not args.no_color)
                prev = draw_frame(frame, prev)
                time.sleep(.025)
        except KeyboardInterrupt: pass

if __name__=='__main__': main()
