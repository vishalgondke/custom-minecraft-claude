"""
Mini-craft: de_dust2 (3 levels)
===============================
A first-person voxel game built with the Ursina engine.

Three hand-tuned levels, each with an entirely different procedurally-built
world and rising difficulty:

  Level 1 - Desert Dust   : the classic sandy de_dust2 arena. Easy.
  Level 2 - Jungle Oasis  : bigger, greener, lots of water and trees. Harder.
  Level 3 - Volcano Hell  : a dark volcanic wasteland, three volcanoes, swarms
                            of hunters. Brutal.

Clear every sheep and hunter in a level to advance. Survive all three to win.

Weapons (1-4 / Q to cycle): gun, knife, bow, grenade.
Controls: WASD move  Mouse look  Space jump  LMB attack  RMB place  Esc quit.

Everything installs into the project-local ./.venv folder.
"""

import math
import random
from pathlib import Path

from ursina import (
    Ursina, Entity, Button, Sky, DirectionalLight, AmbientLight, Text, Audio,
    camera, scene, mouse, held_keys, color, raycast, destroy, application,
    Vec2, Vec3, BoxCollider, window, time, invoke,
)
from ursina.prefabs.first_person_controller import FirstPersonController

# ---------------------------------------------------------------------------
# Engine init
# ---------------------------------------------------------------------------
app = Ursina()
application.asset_folder = Path(__file__).parent
window.title = "Mini-craft : de_dust2  (3 levels)"
window.fps_counter.enabled = True
window.exit_button.visible = False

GRAVITY = 14.0
PLAYER_SPAWN_CELL = (8, 8)
C_CRATE = color.hsv(30, 0.55, 0.62)

# ---------------------------------------------------------------------------
# Sound
# ---------------------------------------------------------------------------
def load_sound(name):
    try:
        return Audio("sounds/" + name, autoplay=False)
    except Exception as exc:
        print("could not load sound", name, exc)
        return None

SND = {k: load_sound(k) for k in
       ("gunshot", "knife", "hurt", "sheep", "hunter", "switch", "bow", "explosion")}

def play(key):
    s = SND.get(key)
    if s:
        s.play()

# ---------------------------------------------------------------------------
# Mutable world state (reset every level)
# ---------------------------------------------------------------------------
WIDTH, HEIGHT = 56, 44
world_root = None
ground = None

solid_cells, water_cells, lava_cells, occupied = set(), set(), set(), set()
lava_height = {}
water_planes, waterfall_fx = [], []
sheep_list, hunter_list, projectiles = [], [], []
chest_list, collectible_list, breakable_list = [], [], []
lava_mesh = None        # the single combined lava mesh (animated)
batches = {}            # name -> Batch (combined static geometry)

# theme / difficulty (set by build_level)
THEME_WALL = color.white
HUNTER_HP = 2
SPEED_MULT = 1.0
ARCHER_FIRE = 2.4

# progression / player state
level_index = 0
total_sheep = total_hunters = 0
points = 0              # score earned this level
total_points = 0        # cumulative score across levels
level_timer = 0.0       # seconds left before this level auto-advances
LEVEL_SECONDS = 120     # auto-advance after 2 minutes
health = 100.0
player_dead = False
respawn_timer = 0.0
transitioning = won = False
transition_timer = intro_timer = 0.0
attack_cd = fx_t = 0.0

# --- polish ---
cam_shake = 0.0          # decays to 0; drives per-frame rotation jitter
bob_t    = 0.0           # phase accumulator for walking camera bob

# --- perf ---
_last_timer_sec = -1     # only rebuild HUD text when the displayed second changes

# --- combo ---
combo        = 0
combo_timer  = 0.0
COMBO_WINDOW = 2.0       # seconds before combo resets

# --- stamina ---
stamina          = 100.0
STAMINA_MAX      = 100.0
stamina_exhausted = False   # exhaustion lock: can't sprint until fully above 20
stamina_regen_lock = 0.0    # seconds of forced regen after exhaustion

# --- ammo ---
ammo     = {"gun": 30, "bow": 6, "grenade": 3}
MAX_AMMO = {"gun": 30, "bow": 6, "grenade": 3}
reloading = False
reload_timer = 0.0
reload_weapon = None    # which weapon is actually reloading (may differ from current_weapon)
RELOAD_TIME  = {"gun": 1.4, "bow": 0.8, "grenade": 0.0}

# --- upgrades (persist across levels within a run) ---
dmg_mult    = 1.0    # applied to all enemy damage dealt
speed_bonus = 0.0    # added to player base speed
armor       = 0.0    # fraction of incoming damage blocked (0.0–0.5)
max_hp      = 100.0  # raised by HP upgrades
chest_mult  = 1.0    # chest reward multiplier
combo_ext   = 0.0    # extra seconds on combo window
upgrade_pending   = False
upgrade_cards     = []   # UI entity list for the upgrade screen
_upgrade_choices  = []   # (label, description, apply_fn) for current offer

# ---------------------------------------------------------------------------
# Grid helpers
# ---------------------------------------------------------------------------
def in_bounds(x, z, margin=1):
    return margin <= x < WIDTH - margin and margin <= z < HEIGHT - margin

def cell_free(x, z):
    c = (x, z)
    return (in_bounds(x, z) and c not in occupied
            and c not in water_cells and c not in lava_cells)

def _blocked(x, z):
    cx, cz = int(round(x)), int(round(z))
    if not in_bounds(cx, cz):
        return True
    return (cx, cz) in solid_cells

def random_open():
    for _ in range(300):
        x, z = random.randint(3, WIDTH - 4), random.randint(3, HEIGHT - 4)
        if cell_free(x, z) and (abs(x - PLAYER_SPAWN_CELL[0]) > 6
                                or abs(z - PLAYER_SPAWN_CELL[1]) > 6):
            return (x, z)
    for _ in range(200):            # Bug 5: relax distance constraint before giving up
        x, z = random.randint(3, WIDTH - 4), random.randint(3, HEIGHT - 4)
        if cell_free(x, z):
            return (x, z)
    return (WIDTH // 2, HEIGHT // 2)


def _hunter_passable(x, z):
    """Bug 4: hunters avoid water and lava, not just solid walls."""
    c = (int(round(x)), int(round(z)))
    return not _blocked(x, z) and c not in water_cells and c not in lava_cells

# ---------------------------------------------------------------------------
# Voxel
# ---------------------------------------------------------------------------
class Voxel(Button):
    def __init__(self, position=(0, 0, 0), block_color=color.white, texture="white_cube"):
        super().__init__(
            parent=world_root, position=position, model="cube", origin_y=0.5,
            texture=texture, color=block_color,
            highlight_color=color.hsv(60, 0.2, 1.0),
        )


class Batch:
    """Collects many cubes then merges them into ONE mesh (one draw call).

    add_voxel uses the same grid convention as Voxel (a block "at height gy"
    occupies y in [gy-1, gy]); add_decor places a free-floating cube by centre.
    """
    def __init__(self, texture, with_collider=False):
        self.e = Entity(parent=world_root)
        self.texture = texture
        self.with_collider = with_collider
        self.count = 0

    def add_voxel(self, x, gy, z, col=color.white):
        Entity(parent=self.e, model="cube", color=col, position=(x, gy - 0.5, z))
        self.count += 1

    def add_decor(self, position, col=color.white, scale=1):
        Entity(parent=self.e, model="cube", color=col, position=position, scale=scale)
        self.count += 1

    def finalize(self):
        if self.count:
            self.e.combine()                 # merge all children into one mesh
            self.e.texture = self.texture
            if self.with_collider:
                self.e.collider = "mesh"
        return self.e

# ---------------------------------------------------------------------------
# Enemies & projectiles
# ---------------------------------------------------------------------------
def _random_dir():
    a = random.uniform(0, math.tau)
    return Vec3(math.sin(a), 0, math.cos(a))

class Sheep(Entity):
    def __init__(self, position=(0, 0, 0)):
        super().__init__(parent=world_root, position=position)
        wool = color.hsv(0, 0, 0.95)
        skin = color.hsv(25, 0.25, 0.35)
        Entity(parent=self, model="cube", color=wool, scale=(1.0, 0.9, 1.5), y=0.7)
        Entity(parent=self, model="cube", color=skin, position=(0, 0.85, 0.95), scale=0.55)
        for dx in (-0.35, 0.35):
            for dz in (-0.5, 0.5):
                Entity(parent=self, model="cube", color=skin,
                       position=(dx, 0.2, dz), scale=(0.2, 0.45, 0.2))
        self.combine()      # one mesh per sheep
        self.collider = BoxCollider(self, center=Vec3(0, 0.6, 0), size=Vec3(1, 1.2, 1.6))
        self.alive = True
        self.speed = random.uniform(1.0, 1.8)
        self.dir = _random_dir()
        self.turn_timer = random.uniform(1, 3)

    def update(self):
        if not self.alive:
            return
        if (round(self.x), round(self.z)) in lava_cells:
            self.die(); return
        self.turn_timer -= time.dt
        if self.turn_timer <= 0:
            self.turn_timer = random.uniform(1, 3)
            self.dir = _random_dir()
        nxt = self.position + self.dir * self.speed * time.dt
        if _blocked(nxt.x, nxt.z):
            self.dir = -self.dir
        else:
            self.position = nxt
        self.rotation_y = math.degrees(math.atan2(self.dir.x, self.dir.z))

    def die(self):
        self.alive = False
        spawn_particles(self.world_position + Vec3(0, 0.5, 0),
                        color.hsv(0, 0, 0.92), count=10, speed=4.0)
        play("sheep")
        refresh_hud()
        self.animate_scale(0, duration=0.18)
        destroy(self, delay=0.2)


class Hunter(Entity):
    def __init__(self, position, cloth):
        super().__init__(parent=world_root, position=position)
        skin = color.hsv(28, 0.5, 0.75)
        Entity(parent=self, model="cube", color=cloth, scale=(0.8, 1.1, 0.45), y=1.0)
        Entity(parent=self, model="cube", color=skin, scale=0.5, y=1.75)
        for dx in (-0.45, 0.45):
            Entity(parent=self, model="cube", color=cloth, scale=(0.22, 0.9, 0.22),
                   position=(dx, 1.0, 0))
        for dx in (-0.22, 0.22):
            Entity(parent=self, model="cube", color=color.hsv(0, 0, 0.15),
                   scale=(0.28, 0.7, 0.28), position=(dx, 0.35, 0))
        self.combine()      # one mesh per hunter
        self.collider = BoxCollider(self, center=Vec3(0, 1.0, 0), size=Vec3(0.9, 2.0, 0.9))
        self.health = HUNTER_HP
        self.alive = True
        self.speed = random.uniform(1.8, 2.6) * SPEED_MULT
        self.attack_cd = random.uniform(0.5, 2.0)
        # AI state machine: "patrol" → "alert" → "chase"
        self.state = "patrol"
        self.patrol_dir = _random_dir()
        self.patrol_timer = random.uniform(1.5, 3.5)
        self.last_seen = None    # world position where player was last seen
        self._los_check_cd = random.uniform(0, 0.2)   # stagger LOS raycasts

    def move_toward(self, d):
        step = d * self.speed * time.dt
        if _hunter_passable(self.x + step.x, self.z + step.z):
            self.position += step
        elif _hunter_passable(self.x + step.x, self.z):
            self.x += step.x
        elif _hunter_passable(self.x, self.z + step.z):
            self.z += step.z

    def _can_see_player(self, dist):
        """LOS check throttled to ~5 Hz per hunter to avoid raycast spam."""
        self._los_check_cd -= time.dt
        if self._los_check_cd > 0:
            return self.state == "chase"   # assume last known state between checks
        self._los_check_cd = 0.2
        if dist > 22:
            return False
        origin = self.world_position + Vec3(0, 1.4, 0)
        target = player.world_position + Vec3(0, 1.0, 0)
        direction = (target - origin).normalized()
        hit = raycast(origin, direction, distance=dist + 1, ignore=[self, player], debug=False)
        return not hit.hit

    def update(self):
        if not self.alive or player_dead or transitioning:
            return
        if (round(self.x), round(self.z)) in lava_cells:
            self.hit(99); return
        to = player.world_position - self.world_position
        to.y = 0
        dist = to.length()
        if dist < 0.001:
            self.attack_cd -= time.dt; return

        d = to / dist

        # --- state transitions ---
        sees = self._can_see_player(dist)
        if sees:
            self.last_seen = Vec3(player.world_position)
            if dist <= 18:
                self.state = "chase"
            else:
                self.state = "alert"
        elif self.state == "chase" and dist > 20:
            self.state = "alert"   # lost sight: investigate last known position
        elif self.state == "alert" and self.last_seen is not None:
            to_ls = self.last_seen - self.world_position
            to_ls.y = 0
            if to_ls.length() < 1.5:
                self.last_seen = None
                self.state = "patrol"

        if self.state == "patrol":
            self.rotation_y = math.degrees(math.atan2(self.patrol_dir.x, self.patrol_dir.z))
            self._do_patrol()
        elif self.state == "alert" and self.last_seen is not None:
            ls_dir = (self.last_seen - self.world_position)
            ls_dir.y = 0
            ls_len = ls_dir.length()
            if ls_len > 0.5:
                self.rotation_y = math.degrees(math.atan2(ls_dir.x, ls_dir.z))
                self.move_toward(ls_dir / ls_len)
        else:
            self.rotation_y = math.degrees(math.atan2(d.x, d.z))
            self.act(d, dist)

        self.attack_cd -= time.dt

    def _do_patrol(self):
        self.patrol_timer -= time.dt
        if self.patrol_timer <= 0:
            self.patrol_dir = _random_dir()
            self.patrol_timer = random.uniform(1.5, 3.5)
        nxt_x = self.x + self.patrol_dir.x * self.speed * 0.6 * time.dt
        nxt_z = self.z + self.patrol_dir.z * self.speed * 0.6 * time.dt
        if _hunter_passable(nxt_x, nxt_z):
            self.x, self.z = nxt_x, nxt_z
        else:
            self.patrol_dir = _random_dir()

    def act(self, d, dist):
        raise NotImplementedError

    def hit(self, dmg):
        self.health -= dmg
        play("hunter")
        if self.health <= 0 and self.alive:
            self.die()

    def die(self):
        self.alive = False
        spawn_particles(self.world_position + Vec3(0, 1.0, 0),
                        color.hsv(0, 0.8, 0.75), count=14, speed=6.0)
        refresh_hud()
        self.animate_scale(0, duration=0.22)
        destroy(self, delay=0.25)


class KnifeHunter(Hunter):
    def __init__(self, position):
        super().__init__(position, cloth=color.hsv(0, 0.7, 0.55))

    def act(self, d, dist):
        if dist > 1.6:
            self.move_toward(d)
        elif self.attack_cd <= 0:
            self.attack_cd = 1.0
            damage_player(12)


class ArcherHunter(Hunter):
    def __init__(self, position):
        super().__init__(position, cloth=color.hsv(150, 0.6, 0.45))
        self.speed *= 0.85

    def act(self, d, dist):
        if dist > 16:
            self.move_toward(d)
        elif dist < 8:
            self.move_toward(-d)
        if self.attack_cd <= 0 and dist < 24:
            self.attack_cd = ARCHER_FIRE
            origin = self.world_position + Vec3(0, 1.6, 0)
            aim = (player.world_position + Vec3(0, 1.0, 0) - origin).normalized()
            Arrow(origin + aim, aim * 28 + Vec3(0, 4, 0), owner="enemy")


boss_spawned = False   # only one boss per level


class BossHunter(Hunter):
    """Oversized hunter with 8× HP, alternates charging and shooting arrows."""
    def __init__(self, position):
        super().__init__(position, cloth=color.hsv(280, 0.85, 0.7))
        self.health = HUNTER_HP * 8
        self.speed  = (random.uniform(1.8, 2.6) * SPEED_MULT) * 0.9
        self.scale  = Vec3(1, 1, 1)
        self.animate_scale(1.8, duration=0.5)    # dramatic entrance grow
        self.phase = "charge"
        self.phase_timer = random.uniform(2.5, 4.0)
        # floating health bar above the boss
        self._hbar_bg = Entity(parent=camera.ui, model="quad",
                               color=color.hsv(0, 0, 0.15), scale=(0.4, 0.025),
                               position=Vec2(0, 0.38))
        self._hbar_fg = Entity(parent=camera.ui, model="quad",
                               color=color.red, origin=(-0.5, 0),
                               scale=(0.4, 0.025), position=Vec2(-0.2, 0.38))
        t = Text(text="BOSS", parent=camera.ui, scale=1.2,
                 color=color.red, position=Vec2(0, 0.41), origin=(0, 0))
        self._boss_label = t
        popup("BOSS SPAWNED!", color.red)
        trigger_shake(0.8)

    def act(self, d, dist):
        self.phase_timer -= time.dt
        if self.phase_timer <= 0:
            self.phase = "shoot" if self.phase == "charge" else "charge"
            self.phase_timer = random.uniform(2.0, 3.5)
        if self.phase == "charge":
            self.move_toward(d)
            if self.attack_cd <= 0 and dist < 2.0:
                self.attack_cd = 1.2
                damage_player(18)
        else:
            if dist < 6:
                self.move_toward(-d)
            if self.attack_cd <= 0 and dist < 28:
                self.attack_cd = 1.0
                origin = self.world_position + Vec3(0, 1.6, 0)
                aim = (player.world_position + Vec3(0, 1.0, 0) - origin).normalized()
                Arrow(origin + aim, aim * 24 + Vec3(0, 3, 0), owner="enemy")
        # update floating health bar
        if self._hbar_fg:
            frac = max(0, self.health / (HUNTER_HP * 8))
            self._hbar_fg.scale_x = 0.4 * frac

    def die(self):
        if self._hbar_bg:
            destroy(self._hbar_bg)
            destroy(self._hbar_fg)
            destroy(self._boss_label)
        # drop a guaranteed large chest
        cx, cz = random_open()
        c = Chest((cx, cz))
        c.reward = ("pts", 500)
        chest_list.append(c)
        popup("BOSS DEFEATED! +500 pts chest dropped!", color.yellow)
        super().die()


class Arrow(Entity):
    def __init__(self, position, velocity, owner):
        super().__init__(parent=world_root, model="cube", color=color.hsv(30, 0.5, 0.5),
                         scale=(0.12, 0.12, 0.9), position=position)
        Entity(parent=self, model="cube", color=color.hsv(0, 0, 0.9),
               scale=(2, 2, 0.2), position=(0, 0, 0.5))
        self.vel = Vec3(velocity)
        self.owner = owner
        self.life = 4.0
        projectiles.append(self)

    def update(self):
        self.vel += Vec3(0, -GRAVITY, 0) * time.dt
        self.position += self.vel * time.dt
        if self.vel.length() > 0:
            self.look_at(self.position + self.vel)
        self.life -= time.dt
        if (self.y < 0.1 or self.life <= 0
                or (self.y < 2.3 and _blocked(self.x, self.z))):
            self._remove(); return
        if self.owner == "player":
            targets = ([s for s in sheep_list if s.alive] + [h for h in hunter_list if h.alive] +
                       [c for c in chest_list if not c.opened] +
                       [b for b in breakable_list if not b.broken])
            for e in targets:
                if (e.world_position + Vec3(0, 0.8, 0) - self.world_position).length() < 1.1:
                    if not _hit_enemy(e, 3):
                        _hit_interactive(e)
                    self._remove(); return
        else:
            if (player.world_position + Vec3(0, 1, 0) - self.world_position).length() < 1.3:
                damage_player(10); trigger_shake(0.35); self._remove()

    def _remove(self):
        if self in projectiles:
            projectiles.remove(self)
        destroy(self)


class Grenade(Entity):
    def __init__(self, position, velocity):
        super().__init__(parent=world_root, model="sphere", color=color.hsv(120, 0.6, 0.4),
                         scale=0.3, position=position)
        self.vel = Vec3(velocity)
        self.fuse = 1.5
        projectiles.append(self)

    def update(self):
        self.vel += Vec3(0, -GRAVITY, 0) * time.dt
        self.position += self.vel * time.dt
        if self.y < 0.25:
            self.y = 0.25
            self.vel.y *= -0.45
            self.vel.x *= 0.6
            self.vel.z *= 0.6
        self.fuse -= time.dt
        if self.fuse <= 0:
            self.explode()

    def explode(self):
        play("explosion")
        trigger_shake(1.2)
        _alert_nearby_hunters(radius=18.0)
        spawn_particles(self.world_position, color.hsv(25, 0.9, 1.0), count=22, speed=9.0)
        boom = Entity(parent=world_root, model="sphere", color=color.hsv(25, 0.9, 1.0),
                      position=self.world_position, scale=0.5)
        boom.animate_scale(9, duration=0.35)
        boom.animate("alpha", 0, duration=0.35)
        destroy(boom, delay=0.4)
        R = 5.0
        for e in [s for s in sheep_list if s.alive] + [h for h in hunter_list if h.alive]:
            if (e.world_position - self.world_position).length() < R:
                _hit_enemy(e, 5)
        for e in ([c for c in chest_list if not c.opened] +
                  [b for b in breakable_list if not b.broken]):
            if (e.world_position - self.world_position).length() < R:
                _hit_interactive(e)
        if (player.world_position - self.world_position).length() < R:
            damage_player(30)
        if self in projectiles:
            projectiles.remove(self)
        destroy(self)

# ---------------------------------------------------------------------------
# Exploration: Chests, Collectibles, Breakables
# ---------------------------------------------------------------------------

class Chest(Entity):
    """Golden chest — hit with any weapon to open and claim a reward."""
    _REWARDS = [("pts", 50), ("pts", 100), ("pts", 200), ("pts", 500), ("hp", 40)]

    def __init__(self, position):
        x, z = position
        super().__init__(parent=world_root, position=Vec3(x, 0.38, z))
        self.body = Entity(parent=self, model="cube",
                           color=color.hsv(44, 0.85, 0.78),
                           scale=(0.85, 0.58, 0.85))
        self.lid = Entity(parent=self, model="cube",
                          color=color.hsv(44, 0.90, 0.62),
                          scale=(0.85, 0.20, 0.85), position=(0, 0.39, 0))
        self.glow = Entity(parent=self, model="sphere",
                           color=color.hsv(55, 0.35, 1.0),
                           scale=0.16, position=(0, 0.68, 0))
        self.glow.alpha = 0.75
        self.collider = BoxCollider(self, center=Vec3(0, 0.38, 0),
                                    size=Vec3(1.0, 1.0, 1.0))
        self.opened = False
        self.reward = random.choice(self._REWARDS)
        self._ph = random.uniform(0, 6)

    def update(self):
        if self.opened:
            return
        self._ph += time.dt
        self.glow.y = 0.68 + math.sin(self._ph * 3.0) * 0.07
        self.glow.alpha = 0.55 + math.sin(self._ph * 2.2) * 0.28

    def open(self):
        global points, health
        if self.opened:
            return
        self.opened = True
        kind, amount = self.reward
        spawn_particles(self.world_position + Vec3(0, 0.5, 0),
                        color.hsv(50, 0.9, 1.0), count=18, speed=5)
        trigger_shake(0.22)
        if kind == "pts":
            scaled_pts = int(amount * chest_mult)
            points += scaled_pts
            popup(f"+{scaled_pts} pts!", color.yellow)
        else:
            health = min(max_hp, health + amount)
            popup(f"+{amount} HP!", color.lime)
        # 50% chance to also drop ammo for a random weapon
        if random.random() < 0.5:
            w = random.choice(["gun", "bow", "grenade"])
            _give_ammo(w, {"gun": 10, "bow": 3, "grenade": 1}[w])
        play("switch")
        refresh_hud()
        self.lid.animate_position(Vec3(0, 0.90, -0.42), duration=0.25)
        self.lid.animate_rotation((-55, 0, 0), duration=0.25)
        destroy(self.glow, delay=0.1)
        if self in chest_list:
            chest_list.remove(self)
        destroy(self, delay=2.0)


class Collectible(Entity):
    """Floating orb — walk close to auto-collect."""
    _KINDS = [
        ("pts",  25, color.hsv(60,  0.9, 1.0)),
        ("pts",  75, color.hsv(200, 0.8, 1.0)),
        ("hp",   20, color.hsv(0,   0.8, 1.0)),
        ("pts", 150, color.hsv(280, 0.7, 1.0)),
    ]

    def __init__(self, position):
        x, z = position
        super().__init__(parent=world_root, position=Vec3(x, 0.85, z))
        kind, amount, col = random.choice(self._KINDS)
        self.orb  = Entity(parent=self, model="sphere", color=col, scale=0.32)
        self.ring = Entity(parent=self, model="sphere", color=col,
                           scale=(0.52, 0.07, 0.52))
        self.ring.alpha = 0.45
        self.kind   = kind
        self.amount = amount
        self.col    = col
        self.collected = False
        self._ph = random.uniform(0, 6)

    def update(self):
        if self.collected:
            return
        self._ph += time.dt
        self.y = 0.85 + math.sin(self._ph * 2.0) * 0.20
        self.rotation_y += time.dt * 88
        dx = self.x - player.x
        dz = self.z - player.z
        if dx * dx + dz * dz < 2.2 ** 2:
            self.collect()

    def collect(self):
        global points, health
        if self.collected:
            return
        self.collected = True
        spawn_particles(self.world_position, self.col, count=10, speed=3)
        trigger_shake(0.08)
        if self.kind == "pts":
            points += self.amount
            popup(f"+{self.amount} pts!", color.yellow)
        else:
            health = min(100.0, health + self.amount)
            popup(f"+{self.amount} HP!", color.lime)
        play("switch")
        refresh_hud()
        if self in collectible_list:
            collectible_list.remove(self)
        destroy(self)


class Breakable(Entity):
    """Barrel or cracked-wall panel — any weapon destroys it."""

    def __init__(self, position, cell=None, is_wall=False):
        x, z = position
        if is_wall:
            super().__init__(parent=world_root, model="cube",
                             position=Vec3(x, 1.0, z),
                             color=color.hsv(28, 0.30, 0.55),
                             scale=(1.0, 2.0, 1.0), collider="box")
        else:
            super().__init__(parent=world_root, model="cube",
                             position=Vec3(x, 0.45, z),
                             color=color.hsv(16, 0.58, 0.44),
                             scale=(0.72, 0.88, 0.72))
            Entity(parent=self, model="cube", color=color.hsv(0, 0, 0.25),
                   scale=(1.08, 0.10, 1.08), position=(0,  0.22, 0))
            Entity(parent=self, model="cube", color=color.hsv(0, 0, 0.25),
                   scale=(1.08, 0.10, 1.08), position=(0, -0.22, 0))
            self.combine()
            self.collider = BoxCollider(self, size=Vec3(0.8, 1.0, 0.8))
        self.cell   = cell
        self.is_wall = is_wall
        self.broken = False
        if cell:
            occupied.add(cell)
            if is_wall:
                solid_cells.add(cell)

    def break_it(self):
        if self.broken:
            return
        self.broken = True
        spawn_particles(self.world_position, self.color, count=9, speed=3.5)
        trigger_shake(0.12)
        play("hurt")
        if self.cell and self.is_wall:
            solid_cells.discard(self.cell)
        self.animate_scale(0, duration=0.14)
        if self in breakable_list:
            breakable_list.remove(self)
        destroy(self, delay=0.18)


# ---------------------------------------------------------------------------
# World-building helpers (all parent to the current world_root)
# ---------------------------------------------------------------------------
def add_wall(x, z):
    batches["wall"].add_voxel(x, 1, z, THEME_WALL)
    batches["wall"].add_voxel(x, 2, z, THEME_WALL)
    solid_cells.add((x, z)); occupied.add((x, z))

def building(x0, z0, w, h):
    door = (x0 + w // 2, z0)
    for x in range(x0, x0 + w):
        for z in range(z0, z0 + h):
            if (x in (x0, x0 + w - 1) or z in (z0, z0 + h - 1)) and (x, z) != door \
                    and in_bounds(x, z):
                add_wall(x, z)
            occupied.add((x, z))

def lake(x0, z0, w, h):
    region = {(x, z) for x in range(x0 - 1, x0 + w + 1)
              for z in range(z0 - 1, z0 + h + 1)}
    if not all(in_bounds(x, z) for x, z in region) or (region & occupied):
        return False
    for x in range(x0, x0 + w):
        for z in range(z0, z0 + h):
            water_cells.add((x, z)); occupied.add((x, z))
    cx, cz = x0 + w / 2 - 0.5, z0 + h / 2 - 0.5
    Entity(parent=world_root, model="plane", texture="textures/water",
           color=color.hsv(210, 0.7, 0.45), position=(cx, 0.02, cz),
           scale=(w, 1, h), texture_scale=(w, h))
    surf = Entity(parent=world_root, model="plane", texture="textures/water",
                  color=color.white, position=(cx, 0.09, cz),
                  scale=(w, 1, h), texture_scale=(w / 2, h / 2))
    surf.alpha = 0.72
    water_planes.append([surf, 0.09, random.uniform(0, 6)])
    return True

def add_waterfall(x, z, height):
    for dz in range(2):
        for dx in range(3):
            cx, cz = x + dx, z + dz
            if in_bounds(cx, cz):
                for hgt in range(1, height + 1):
                    batches["rock"].add_voxel(cx, hgt, cz)
                solid_cells.add((cx, cz)); occupied.add((cx, cz))
    for dx in range(3):
        wf = Entity(parent=world_root, model="quad", double_sided=True,
                    texture="textures/waterfall", color=color.white,
                    position=(x + dx, height / 2 + 0.4, z + 2.05),
                    scale=(1, height + 0.8, 1), texture_scale=(1, height))
        wf.alpha = 0.8
        waterfall_fx.append(wf)
    pool = Entity(parent=world_root, model="plane", texture="textures/water",
                  color=color.white, position=(x + 1, 0.12, z + 3),
                  scale=(4, 1, 3), texture_scale=(2, 1.5))
    pool.alpha = 0.7
    water_planes.append([pool, 0.12, random.uniform(0, 6)])
    for _ in range(5):
        m = Entity(parent=world_root, model="quad", color=color.white,
                   position=(x + random.uniform(0, 2), random.uniform(0.3, 1.2),
                             z + 2.6 + random.uniform(-0.3, 0.3)),
                   scale=random.uniform(0.4, 0.9), billboard=True)
        m.alpha = 0.25

def add_lava_block(x, h, z):
    if not in_bounds(x, z):
        return
    batches["lava"].add_voxel(x, h, z)
    lava_cells.add((x, z)); lava_height[(x, z)] = h

def build_volcano(vx, vz, max_r, h_top):
    for dz in range(-max_r - 2, max_r + 3):
        for dx in range(-max_r - 2, max_r + 3):
            occupied.add((vx + dx, vz + dz))
    for h in range(1, h_top + 1):       # hollow rock shell
        r = max_r - h + 1
        inner = (r - 1.4) ** 2
        for dz in range(-r, r + 1):
            for dx in range(-r, r + 1):
                d2 = dx * dx + dz * dz
                if inner < d2 <= r * r:
                    gx, gz = vx + dx, vz + dz
                    if in_bounds(gx, gz):
                        batches["rock"].add_voxel(gx, h, gz)
                        solid_cells.add((gx, gz))
    for dz in range(-1, 2):             # crater
        for dx in range(-1, 2):
            add_lava_block(vx + dx, h_top, vz + dz)
    for ang in (0.4, 2.3, 4.0, 5.3):    # flowing streams + base pools
        dx, dz = math.sin(ang), math.cos(ang)
        for rr in range(2, max_r + 2):
            gx, gz = vx + round(dx * rr), vz + round(dz * rr)
            if (gx, gz) not in solid_cells:
                add_lava_block(gx, max(1, h_top - rr + 1), gz)
        bx, bz = vx + round(dx * (max_r + 1)), vz + round(dz * (max_r + 1))
        for ox in range(-1, 2):
            for oz in range(-1, 2):
                px, pz = bx + ox, bz + oz
                if in_bounds(px, pz) and (px, pz) not in solid_cells:
                    batches["lava"].add_decor((px, 0.1, pz), scale=(1, 0.4, 1))
                    lava_cells.add((px, pz)); lava_height[(px, pz)] = 0

def tree(x, z):
    trunk_h = random.randint(3, 4)
    for h in range(1, trunk_h + 1):
        batches["bark"].add_voxel(x, h, z)
    batches["leaf"].add_decor((x, trunk_h + 0.9, z), scale=2.6)
    batches["leaf"].add_decor((x, trunk_h + 2.1, z), scale=1.6)
    solid_cells.add((x, z)); occupied.add((x, z))

def bush(x, z):
    batches["leaf"].add_decor((x, 0.4, z), scale=(1.1, 0.8, 1.1))
    occupied.add((x, z))

def rubble(x, z):
    batches["rock"].add_decor((x, 0.3, z), scale=random.uniform(0.6, 1.0))
    occupied.add((x, z))


def secret_path(x, z):
    """Two breakable wall blocks concealing a chest two cells behind."""
    for dx in range(2):
        if not cell_free(x + dx, z):
            return False
    cx, cz = random.choice([(x, z + 2), (x + 1, z + 2)])
    if not cell_free(cx, cz):
        return False
    for dx in range(2):
        b = Breakable((x + dx, z), cell=(x + dx, z), is_wall=True)
        breakable_list.append(b)
    c = Chest((cx, cz))
    chest_list.append(c)
    occupied.add((cx, cz))
    return True

# ---------------------------------------------------------------------------
# Player, weapons, HUD  (created once, persist across levels)
# ---------------------------------------------------------------------------
player = FirstPersonController(position=Vec3(PLAYER_SPAWN_CELL[0], 3, PLAYER_SPAWN_CELL[1]),
                               speed=7)
player.cursor.visible = False

# Sky + lights are created ONCE and recoloured per level. (Recreating a Sky each
# level leaks stale entries into Ursina's class-level Sky.instances list, which
# the DirectionalLight's shadow pass later tries to disable -> Panda3D assertion
# crash on level 2+.)
sky = Sky()
sun = DirectionalLight()
sun.look_at(Vec3(1, -1.6, 1))
ambient = AmbientLight(color=color.hsv(0, 0, 0.6))

gun = Entity(parent=camera, model="cube", color=color.hsv(220, 0.1, 0.18),
             scale=(0.25, 0.18, 0.9), position=(0.55, -0.45, 1.0))
Entity(parent=gun, model="cube", color=color.hsv(220, 0.1, 0.10),
       scale=(0.45, 0.45, 1.1), position=(0, 0.05, 0.55))
GUN_REST = Vec3(0.55, -0.45, 1.0)

knife = Entity(parent=camera, model="cube", color=color.hsv(0, 0, 0.85),
               scale=(0.05, 0.06, 0.7), position=(0.45, -0.4, 0.9), rotation=(0, 0, 20))
Entity(parent=knife, model="cube", color=color.hsv(28, 0.6, 0.3),
       scale=(2.2, 2.2, 0.35), position=(0, 0, -0.6))

bow = Entity(parent=camera, model="cube", color=color.hsv(30, 0.6, 0.4),
             scale=(0.08, 1.0, 0.08), position=(0.5, -0.35, 1.0))
Entity(parent=bow, model="cube", color=color.hsv(0, 0, 0.9),
       scale=(0.4, 1.0, 0.4), position=(0, 0, 0.0))

grenade_model = Entity(parent=camera, model="sphere", color=color.hsv(120, 0.6, 0.4),
                       scale=0.18, position=(0.45, -0.4, 0.8))

WEAPONS = ["gun", "knife", "bow", "grenade"]
WEAPON_ENTS = {"gun": gun, "knife": knife, "bow": bow, "grenade": grenade_model}
current_weapon = "gun"
for _name, _ent in WEAPON_ENTS.items():   # only the starting weapon should be visible
    _ent.enabled = (_name == current_weapon)

Entity(parent=camera.ui, model="quad", color=color.white, scale=(0.001, 0.025))
Entity(parent=camera.ui, model="quad", color=color.white, scale=(0.025, 0.001))
damage_overlay = Entity(parent=camera.ui, model="quad", color=color.red, scale=(2, 1), z=1)
damage_overlay.alpha = 0
hit_confirm   = Entity(parent=camera.ui, model="quad", color=color.yellow, scale=(2, 1), z=1)
hit_confirm.alpha = 0
fade_overlay  = Entity(parent=camera.ui, model="quad", color=color.black, scale=(2, 1), z=0.9)
fade_overlay.alpha = 0

HPX = -0.86
Entity(parent=camera.ui, model="quad", color=color.hsv(0, 0, 0.18),
       origin=(-0.5, 0), position=(HPX, -0.40), scale=(0.32, 0.035))
hp_fg = Entity(parent=camera.ui, model="quad", color=color.lime,
               origin=(-0.5, 0), position=(HPX, -0.40), scale=(0.32, 0.035))

# Stamina bar (below HP bar)
Entity(parent=camera.ui, model="quad", color=color.hsv(0, 0, 0.18),
       origin=(-0.5, 0), position=(HPX, -0.445), scale=(0.32, 0.025))
stamina_fg = Entity(parent=camera.ui, model="quad", color=color.hsv(210, 0.8, 0.9),
                    origin=(-0.5, 0), position=(HPX, -0.445), scale=(0.32, 0.025))

score_text  = Text(text="", position=Vec2(-0.86, 0.46), scale=1.1, color=color.white)
weapon_text = Text(text="", position=Vec2(0.45, -0.40), scale=1.3, color=color.yellow)
combo_text  = Text(text="", position=Vec2(0.45, -0.34), scale=1.4, color=color.orange)
status_text = Text(text="", origin=(0, 0), scale=2.2, color=color.azure)
Text(text="WASD move  SHIFT sprint  LMB attack  RMB place  1-4 weapons  R find/reload  ESC quit",
     position=Vec2(-0.86, -0.46), scale=0.8, color=color.hsv(0, 0, 0.85))


def sheep_left():
    return sum(1 for s in sheep_list if s.alive)

def hunters_left():
    return sum(1 for h in hunter_list if h.alive)


def refresh_hud():
    sk = total_sheep - sheep_left()
    hk = total_hunters - hunters_left()
    mm, ss = divmod(max(0, int(level_timer)), 60)
    score_text.text = (f"LEVEL {level_index + 1}/3   "
                       f"Sheep {sk}/{total_sheep}   "
                       f"Hunters {hk}/{total_hunters}   "
                       f"Score {total_points + points}   "
                       f"Time {mm}:{ss:02d}")
    names = {"gun": "GUN", "knife": "KNIFE", "bow": "BOW", "grenade": "GRENADE"}
    if current_weapon in ammo:
        a, m = ammo[current_weapon], MAX_AMMO[current_weapon]
        suffix = f"  {a}/{m}" + (" RELOADING" if reloading and current_weapon == reload_weapon else "")
    else:
        suffix = ""
    weapon_text.text = f"[{names[current_weapon]}]{suffix}"
    frac = max(0.0, health) / 100.0
    hp_fg.scale_x = 0.32 * frac
    hp_fg.color = color.lime if frac > 0.5 else (color.orange if frac > 0.25 else color.red)


def set_weapon(w):
    global current_weapon
    if w == current_weapon:
        return
    current_weapon = w
    for name, ent in WEAPON_ENTS.items():
        ent.enabled = (name == w)
    play("switch")
    camera.animate("fov", 86, duration=0.06)
    camera.animate("fov", 80, duration=0.18, delay=0.06)
    refresh_hud()


def damage_player(amount):
    global health
    if player_dead or transitioning:
        return
    health -= amount * (1.0 - armor)
    play("hurt")
    trigger_shake(min(0.8, float(amount) / 25.0))
    damage_overlay.alpha = min(0.6, damage_overlay.alpha + 0.4)
    damage_overlay.animate("alpha", 0, duration=0.5)
    refresh_hud()
    if health <= 0:
        die()


def die():
    global player_dead, respawn_timer
    if player_dead:
        return
    player_dead = True
    respawn_timer = 2.5
    fade_overlay.alpha = 0
    fade_overlay.animate("alpha", 0.72, duration=0.5)
    status_text.text = "YOU DIED\nrespawning..."


def nearest_target():
    """A remaining enemy to hunt: prefer sheep (harder to find), else a hunter,
    closest to the player."""
    pool = [s for s in sheep_list if s.alive] or [h for h in hunter_list if h.alive]
    if not pool:
        return None
    return min(pool, key=lambda e: (e.world_position - player.world_position).length())


def place_near(target):
    """Move the player a few tiles from `target` (on open ground) and face it."""
    tx, tz = round(target.x), round(target.z)
    spot = None
    for _ in range(80):
        ang, dist = random.uniform(0, math.tau), random.uniform(4, 7)
        x, z = int(tx + math.cos(ang) * dist), int(tz + math.sin(ang) * dist)
        if (in_bounds(x, z) and (x, z) not in solid_cells
                and (x, z) not in lava_cells and (x, z) not in water_cells):
            spot = (x, z)
            break
    x, z = spot if spot else (tx, tz)
    player.position = Vec3(x, 3, z)
    player.air_time = 0
    player.rotation_y = math.degrees(math.atan2(tx - x, tz - z))   # look at target


def respawn():
    global player_dead, health
    player_dead = False
    health = 100.0
    status_text.text = ""
    target = nearest_target()
    if target is not None:
        place_near(target)            # respawn next to something still to be killed
    else:
        player.position = Vec3(PLAYER_SPAWN_CELL[0], 3, PLAYER_SPAWN_CELL[1])
        player.air_time = 0
    fade_overlay.animate("alpha", 0, duration=0.45)
    refresh_hud()


def locate_target():
    """Manual 'find the last one' helper: teleport beside the nearest remaining
    target without healing."""
    if player_dead or transitioning:
        return
    target = nearest_target()
    if target is not None:
        place_near(target)

# ---------------------------------------------------------------------------
# Attacks
# ---------------------------------------------------------------------------
def _hit_enemy(entity, dmg):
    global points, combo, combo_timer
    scaled = max(1, int(dmg * dmg_mult))
    if isinstance(entity, Sheep) and entity.alive:
        entity.die()
        _register_kill(10)
        flash_hit(); refresh_hud(); return True
    if isinstance(entity, Hunter) and entity.alive:
        entity.hit(scaled)
        flash_hit()
        if not entity.alive:
            base = 30 if isinstance(entity, ArcherHunter) else 20
            _register_kill(base)
            refresh_hud()
        return True
    return False


def _register_kill(base_pts):
    """Award points with combo multiplier and update combo state."""
    global points, combo, combo_timer
    combo += 1
    combo_timer = COMBO_WINDOW + combo_ext
    bonus = int(base_pts * (1.0 + combo * 0.3))
    points += bonus
    if combo >= 2:
        combo_text.text = f"x{combo} COMBO"
        combo_text.color = color.hsv(30 + combo * 8, 0.9, 1.0)
        combo_text.animate_scale(1.6, duration=0.06)
        combo_text.animate_scale(1.4, duration=0.12, delay=0.06)
    if combo >= 5:
        popup("RAMPAGE!", color.red)
        time.time_scale = 0.35
        invoke(lambda: setattr(time, "time_scale", 1.0), delay=0.22)


def _hit_interactive(entity):
    if isinstance(entity, Chest) and not entity.opened:
        entity.open(); return True
    if isinstance(entity, Breakable) and not entity.broken:
        entity.break_it(); return True
    return False


def _dry_fire():
    """Click sound + red weapon label flash when out of ammo."""
    weapon_text.color = color.red
    invoke(lambda: setattr(weapon_text, "color", color.yellow), delay=0.25)
    play("switch")


def _start_reload():
    global reloading, reload_timer, reload_weapon
    if reloading or current_weapon not in ammo:
        return
    if ammo[current_weapon] >= MAX_AMMO[current_weapon]:
        return
    reloading = True
    reload_weapon = current_weapon
    reload_timer = RELOAD_TIME.get(current_weapon, 1.4)
    refresh_hud()


def _give_ammo(weapon, amount):
    """Add ammo for a weapon, used by chests and breakables."""
    if weapon in ammo:
        ammo[weapon] = min(MAX_AMMO[weapon], ammo[weapon] + amount)
        popup(f"+{amount} {weapon.upper()} ammo", color.cyan)
        refresh_hud()


def _alert_nearby_hunters(radius=10.0):
    """Gunshot noise: wake up patrolling hunters within radius."""
    for h in hunter_list:
        if h.alive and h.state == "patrol":
            if (h.world_position - player.world_position).length() < radius:
                h.state = "alert"
                h.last_seen = Vec3(player.world_position)


def shoot_gun():
    if ammo["gun"] <= 0:
        _dry_fire(); _start_reload(); return
    ammo["gun"] -= 1
    play("gunshot")
    _alert_nearby_hunters()
    trigger_shake(0.18)
    gun.position = GUN_REST + Vec3(0, 0, -0.18)
    gun.animate_position(GUN_REST, duration=0.12)
    flash = Entity(parent=gun, model="sphere", color=color.yellow, scale=0.5,
                   position=(0, 0.05, 1.15))
    destroy(flash, delay=0.05)
    hit = raycast(camera.world_position, camera.forward, distance=160,
                  ignore=[player], debug=False)
    if hit.hit:
        if not _hit_enemy(hit.entity, 1):
            _hit_interactive(hit.entity)
    if ammo["gun"] == 0:
        _start_reload()
    refresh_hud()


def swing_knife():
    play("knife")
    knife.rotation = (0, 0, 20)
    knife.animate_rotation((-60, 20, 20), duration=0.08)
    knife.animate_rotation((0, 0, 20), duration=0.18, delay=0.08)
    fwd = camera.forward
    best, best_d = None, 3.0
    extras = ([c for c in chest_list if not c.opened] +
              [b for b in breakable_list if not b.broken])
    for e in ([s for s in sheep_list if s.alive] + [h for h in hunter_list if h.alive] + extras):
        to = e.world_position + Vec3(0, 0.8, 0) - camera.world_position
        d = to.length()
        if d < best_d and to.normalized().dot(fwd) > 0.55:
            best, best_d = e, d
    if best is not None:
        if not _hit_enemy(best, 2):
            _hit_interactive(best)


def fire_bow():
    if ammo["bow"] <= 0:
        _dry_fire(); return
    ammo["bow"] -= 1
    play("bow")
    bow.position = Vec3(0.5, -0.35, 0.85)
    bow.animate_position(Vec3(0.5, -0.35, 1.0), duration=0.2)
    origin = camera.world_position + camera.forward * 1.2
    Arrow(origin, camera.forward * 42 + Vec3(0, 3, 0), owner="player")
    refresh_hud()


def throw_grenade():
    if ammo["grenade"] <= 0:
        _dry_fire(); return
    ammo["grenade"] -= 1
    grenade_model.position = Vec3(0.45, -0.4, 0.6)
    grenade_model.animate_position(Vec3(0.45, -0.4, 0.8), duration=0.2)
    origin = camera.world_position + camera.forward * 1.0 + Vec3(0, -0.2, 0)
    Grenade(origin, camera.forward * 16 + Vec3(0, 7, 0))
    refresh_hud()


def attack():
    global attack_cd
    if (player_dead or transitioning or attack_cd > 0
            or (reloading and current_weapon == reload_weapon)):
        return
    rf = 0.7 if rapid_fire_active else 1.0
    if current_weapon == "gun":
        shoot_gun(); attack_cd = 0.12 * rf
    elif current_weapon == "knife":
        swing_knife(); attack_cd = 0.35
    elif current_weapon == "bow":
        fire_bow(); attack_cd = 0.6 * rf
    else:
        throw_grenade(); attack_cd = 1.1


def place_block():
    t = mouse.hovered_entity
    if t is None or mouse.world_point is None or mouse.normal is None:
        return
    if isinstance(t, (Sheep, Hunter, Arrow, Grenade, Chest, Collectible, Breakable)):
        return
    p, n = Vec3(mouse.world_point), Vec3(mouse.normal)
    nx = round(p.x + n.x * 0.5)
    nz = round(p.z + n.z * 0.5)
    ny = round(p.y + n.y * 0.5 + 0.5)        # grid top (Voxel uses origin_y=0.5)
    Voxel((nx, ny, nz), C_CRATE)

# ---------------------------------------------------------------------------
# Polish: camera shake, hit flash, particles, screen fade
# ---------------------------------------------------------------------------
def trigger_shake(intensity):
    global cam_shake
    cam_shake = max(cam_shake, float(intensity))


def flash_hit():
    hit_confirm.alpha = 0.28
    hit_confirm.animate("alpha", 0, duration=0.14)


def screen_fade(target_alpha, duration=0.5):
    fade_overlay.animate("alpha", target_alpha, duration=duration)


def popup(msg, col=color.yellow):
    t = Text(text=msg, origin=(0, 0), scale=1.6, color=col,
             position=Vec2(0, 0.14))
    t.alpha = 1.0
    t.animate("alpha", 0, duration=1.4, delay=0.3)
    destroy(t, delay=1.9)


def spawn_particles(pos, base_col, count=10, speed=5.0):
    for _ in range(count):
        p = Entity(parent=world_root, model="cube", color=base_col,
                   scale=random.uniform(0.08, 0.24), position=Vec3(pos))
        ang = random.uniform(0, math.tau)
        vy  = random.uniform(2.0, 5.0)
        hs  = random.uniform(1.0, speed)
        dur = random.uniform(0.30, 0.60)
        end = Vec3(pos.x + math.cos(ang) * hs * dur,
                   max(0.1, pos.y + vy * dur - 4.0 * dur * dur),
                   pos.z + math.sin(ang) * hs * dur)
        p.animate_position(end, duration=dur)
        p.animate_scale(0, duration=dur)
        destroy(p, delay=dur + 0.05)


# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------
def hsv(h, s, v):
    return color.hsv(h, s, v)

LEVELS = [
    dict(name="DESERT DUST", size=(56, 44), seed=7,
         sky=hsv(205, 0.35, 0.97), fog=hsv(205, 0.15, 0.95), fog_d=0.010, ambient=0.6,
         ground=color.white, wall=color.white,
         buildings=8, lakes=3, waterfalls=2, trees=40, bushes=25, rubble=25, crates=35,
         volcanoes=[(40, 14, 5, 4)],
         sheep=12, knife=5, archer=2, hp=2, speed=1.0, archer_fire=2.6,
         chests=4, barrels=10, collectibles=6, secrets=2),
    dict(name="JUNGLE OASIS", size=(68, 52), seed=21,
         sky=hsv(160, 0.4, 0.9), fog=hsv(140, 0.2, 0.9), fog_d=0.014, ambient=0.55,
         ground=hsv(100, 0.25, 1.0), wall=hsv(90, 0.18, 0.95),
         buildings=10, lakes=6, waterfalls=3, trees=80, bushes=45, rubble=20, crates=40,
         volcanoes=[(52, 18, 5, 4)],
         sheep=14, knife=8, archer=5, hp=3, speed=1.2, archer_fire=2.2,
         chests=5, barrels=14, collectibles=8, secrets=3),
    dict(name="VOLCANO HELL", size=(80, 60), seed=99,
         sky=hsv(10, 0.6, 0.5), fog=hsv(10, 0.45, 0.45), fog_d=0.020, ambient=0.45,
         ground=hsv(20, 0.4, 0.55), wall=hsv(20, 0.3, 0.6),
         buildings=12, lakes=2, waterfalls=1, trees=28, bushes=15, rubble=35, crates=40,
         volcanoes=[(22, 20, 6, 5), (58, 40, 6, 5), (62, 14, 5, 4)],
         sheep=16, knife=11, archer=8, hp=3, speed=1.45, archer_fire=1.8,
         chests=6, barrels=18, collectibles=10, secrets=4),
]


def clear_level():
    global world_root, lava_mesh
    # BossHunter's health bar/label live on camera.ui, not world_root, so a
    # boss that's still alive when the level ends (e.g. time-up) would
    # otherwise leak its UI onto every subsequent level.
    for h in hunter_list:
        if isinstance(h, BossHunter):
            for ui_ent in (h._hbar_bg, h._hbar_fg, h._boss_label):
                if ui_ent:
                    destroy(ui_ent)
    for lst in (sheep_list, hunter_list, projectiles,
                chest_list, collectible_list, breakable_list):
        lst.clear()
    for s in (solid_cells, water_cells, lava_cells, occupied, lava_height):
        s.clear()
    for lst in (water_planes, waterfall_fx):
        lst.clear()
    batches.clear()
    lava_mesh = None
    if world_root is not None:
        destroy(world_root)


def build_level(i):
    global world_root, ground, lava_mesh, WIDTH, HEIGHT, THEME_WALL, HUNTER_HP
    global SPEED_MULT, ARCHER_FIRE, total_sheep, total_hunters, points, level_timer
    global health, player_dead, intro_timer, boss_spawned, reloading, reload_timer, reload_weapon

    cfg = LEVELS[i]
    clear_level()
    fade_overlay.alpha = 1.0          # cover any frame-freeze during generation
    random.seed(cfg["seed"])
    WIDTH, HEIGHT = cfg["size"]
    THEME_WALL = cfg["wall"]
    HUNTER_HP = cfg["hp"]
    SPEED_MULT = cfg["speed"]
    ARCHER_FIRE = cfg["archer_fire"]

    world_root = Entity()
    # static geometry is merged into a handful of meshes for speed
    batches["wall"] = Batch("textures/sandstone", with_collider=True)
    batches["crate"] = Batch("white_cube", with_collider=True)
    batches["rock"] = Batch("textures/rock")
    batches["bark"] = Batch("textures/bark")
    batches["leaf"] = Batch("textures/leaves")
    batches["lava"] = Batch("textures/lava")

    # atmosphere (persistent sky/lights, just recoloured per level)
    sky.color = cfg["sky"]
    ambient.color = color.hsv(0, 0, cfg["ambient"])
    scene.fog_color = cfg["fog"]
    scene.fog_density = cfg["fog_d"]

    # ground
    gcx, gcz = WIDTH / 2 - 0.5, HEIGHT / 2 - 0.5
    ground = Entity(parent=world_root, model="cube", texture="textures/ground",
                    color=cfg["ground"], texture_scale=(WIDTH, HEIGHT), collider="box",
                    position=(gcx, -0.5, gcz), scale=(WIDTH, 1, HEIGHT))

    # volcanoes (reserve footprints first)
    for (vx, vz, mr, ht) in cfg["volcanoes"]:
        build_volcano(vx, vz, mr, ht)

    # buildings
    placed = att = 0
    while placed < cfg["buildings"] and att < 500:
        att += 1
        w, h = random.randint(5, 9), random.randint(5, 9)
        x0 = random.randint(2, WIDTH - w - 2)
        z0 = random.randint(2, HEIGHT - h - 2)
        if abs(x0 - PLAYER_SPAWN_CELL[0]) < 8 and abs(z0 - PLAYER_SPAWN_CELL[1]) < 8:
            continue
        region = {(x, z) for x in range(x0 - 1, x0 + w + 1)
                  for z in range(z0 - 1, z0 + h + 1)}
        if region & occupied:
            continue
        building(x0, z0, w, h)
        placed += 1

    # lakes
    placed = att = 0
    while placed < cfg["lakes"] and att < 400:
        att += 1
        w, h = random.randint(6, 11), random.randint(6, 11)
        x0 = random.randint(2, WIDTH - w - 2)
        z0 = random.randint(2, HEIGHT - h - 2)
        if abs(x0 - PLAYER_SPAWN_CELL[0]) < 10 and abs(z0 - PLAYER_SPAWN_CELL[1]) < 10:
            continue
        if lake(x0, z0, w, h):
            placed += 1

    # waterfalls
    placed = att = 0
    while placed < cfg["waterfalls"] and att < 300:
        att += 1
        x, z = random.randint(4, WIDTH - 6), random.randint(4, HEIGHT - 8)
        region = {(x + dx, z + dz) for dx in range(3) for dz in range(6)}
        if region & occupied:
            continue
        add_waterfall(x, z, random.randint(3, 5))
        placed += 1

    # nature
    for _ in range(cfg["trees"]):
        x, z = random.randint(2, WIDTH - 3), random.randint(2, HEIGHT - 3)
        if cell_free(x, z):
            tree(x, z)
    for _ in range(cfg["bushes"]):
        x, z = random.randint(2, WIDTH - 3), random.randint(2, HEIGHT - 3)
        if cell_free(x, z):
            bush(x, z)
    for _ in range(cfg["rubble"]):
        x, z = random.randint(2, WIDTH - 3), random.randint(2, HEIGHT - 3)
        if cell_free(x, z):
            rubble(x, z)
    for _ in range(cfg["crates"]):
        x, z = random.randint(2, WIDTH - 3), random.randint(2, HEIGHT - 3)
        if cell_free(x, z):
            batches["crate"].add_voxel(x, 1, z, C_CRATE)
            solid_cells.add((x, z)); occupied.add((x, z))

    # merge all static geometry into single meshes (huge draw-call reduction)
    for b in batches.values():
        b.finalize()
    lava_mesh = batches["lava"].e

    # enemies
    for _ in range(cfg["sheep"]):
        x, z = random_open(); sheep_list.append(Sheep(position=(x, 0, z)))
    for _ in range(cfg["knife"]):
        x, z = random_open(); hunter_list.append(KnifeHunter(position=(x, 0, z)))
    for _ in range(cfg["archer"]):
        x, z = random_open(); hunter_list.append(ArcherHunter(position=(x, 0, z)))

    # --- exploration content (never affects win condition) ---
    for _ in range(cfg["chests"]):
        x, z = random_open()
        if cell_free(x, z):
            chest_list.append(Chest((x, z)))
            occupied.add((x, z))

    for _ in range(cfg["barrels"]):
        x, z = random_open()
        if cell_free(x, z):
            b = Breakable((x, z), cell=(x, z))
            breakable_list.append(b)

    for _ in range(cfg["collectibles"]):
        x, z = random_open()
        if cell_free(x, z):
            collectible_list.append(Collectible((x, z)))
            occupied.add((x, z))

    placed = att = 0
    while placed < cfg["secrets"] and att < 300:
        att += 1
        x = random.randint(4, WIDTH - 7)
        z = random.randint(4, HEIGHT - 7)
        if secret_path(x, z):
            placed += 1

    total_sheep = len(sheep_list)
    total_hunters = len(hunter_list)
    points = 0
    level_timer = LEVEL_SECONDS
    boss_spawned = False
    reloading = False
    reload_timer = 0.0
    reload_weapon = None
    combo_text.text = ""
    health = min(max_hp, 100.0 + 25.0 * (max_hp - 100.0) / 50.0)   # scale with max_hp
    player_dead = False
    # Reset ammo to full at the start of each new level
    ammo.update({k: MAX_AMMO[k] for k in ammo})
    player.position = Vec3(PLAYER_SPAWN_CELL[0], 3, PLAYER_SPAWN_CELL[1])
    player.air_time = 0
    player.speed = 7.0 + speed_bonus
    set_weapon("gun")
    intro_timer = 3.0
    status_text.color = color.azure
    status_text.text = f"LEVEL {i + 1}: {cfg['name']}"
    screen_fade(0, duration=0.75)
    refresh_hud()

# ---------------------------------------------------------------------------
# Upgrade system
# ---------------------------------------------------------------------------
rapid_fire_active = False   # tracked separately since it modifies attack() cooldown


def _upg_speed():
    global speed_bonus
    speed_bonus += 1.4
    player.speed += 1.4

def _upg_damage():
    global dmg_mult
    dmg_mult += 0.5

def _upg_armor():
    global armor
    armor = min(0.5, armor + 0.25)

def _upg_maxhp():
    global max_hp, health
    max_hp = min(150.0, max_hp + 25.0)
    health = min(max_hp, health + 25.0)

def _upg_explorer():
    global chest_mult
    chest_mult *= 2.0

def _upg_rapid():
    global rapid_fire_active
    rapid_fire_active = True

def _upg_combo():
    global combo_ext
    combo_ext += 1.0

def _upg_ammo_cache():
    ammo.update({k: MAX_AMMO[k] for k in ammo})

def _upg_grenade_pack():
    MAX_AMMO["grenade"] += 3
    ammo["grenade"] = min(MAX_AMMO["grenade"], ammo["grenade"] + 3)

def _upg_quiver():
    MAX_AMMO["bow"] += 6
    ammo["bow"] = min(MAX_AMMO["bow"], ammo["bow"] + 6)


_ALL_UPGRADES = [
    ("SPEED BOOST",   "Move 20% faster",            _upg_speed),
    ("DAMAGE UP",     "+50% damage per hit (stacks)", _upg_damage),
    ("STEEL SKIN",    "25% less incoming damage",    _upg_armor),
    ("MAX HP +25",    "Raise max health (cap 150)",  _upg_maxhp),
    ("EXPLORER",      "Chests give 2x points",       _upg_explorer),
    ("RAPID FIRE",    "Gun cooldown -30%",            _upg_rapid),
    ("COMBO MASTER",  "+1s on combo window",         _upg_combo),
    ("AMMO CACHE",    "Full ammo refill all weapons", _upg_ammo_cache),
    ("GRENADE PACK",  "+3 grenades, higher cap",     _upg_grenade_pack),
    ("QUIVER",        "+6 arrows, higher cap",       _upg_quiver),
]


def _apply_upgrade(idx):
    global upgrade_pending
    label, desc, fn = _upgrade_choices[idx]
    fn()
    popup(f"Upgrade: {label}!", color.cyan)
    for card in upgrade_cards:
        destroy(card)
    upgrade_cards.clear()
    upgrade_pending = False
    refresh_hud()


def show_upgrades():
    global upgrade_pending, _upgrade_choices
    upgrade_pending = True
    pool = list(_ALL_UPGRADES)
    random.shuffle(pool)
    _upgrade_choices = pool[:3]
    upgrade_cards.clear()
    for i, (label, desc, _) in enumerate(_upgrade_choices):
        x = -0.38 + i * 0.38
        card_bg = Entity(parent=camera.ui, model="quad",
                         color=color.hsv(220, 0.6, 0.25), scale=(0.34, 0.22), z=0.5,
                         position=(x, -0.05))
        num = Text(text=f"[{i+1}]", parent=camera.ui, scale=1.4,
                   color=color.yellow, position=Vec2(x - 0.11, 0.03))
        lbl = Text(text=label, parent=camera.ui, scale=1.0,
                   color=color.white, position=Vec2(x - 0.15, -0.02))
        dsc = Text(text=desc, parent=camera.ui, scale=0.75,
                   color=color.hsv(0, 0, 0.75), position=Vec2(x - 0.15, -0.07))
        upgrade_cards.extend([card_bg, num, lbl, dsc])
    header = Text(text="CHOOSE AN UPGRADE  (press 1 / 2 / 3)",
                  parent=camera.ui, origin=(0, 0), scale=1.3,
                  color=color.cyan, position=Vec2(0, 0.12))
    upgrade_cards.append(header)


# ---------------------------------------------------------------------------
# Ursina hooks
# ---------------------------------------------------------------------------
def input(key):
    global reloading, reload_timer

    # --- upgrade selection intercepts number keys ---
    if upgrade_pending:
        if key == "1":
            _apply_upgrade(0)
        elif key == "2":
            _apply_upgrade(1)
        elif key == "3":
            _apply_upgrade(2)
        return   # eat all input during upgrade screen

    if key == "left mouse down":
        attack()
    elif key == "right mouse down":
        place_block()
    elif key in ("1", "2", "3", "4"):
        set_weapon(WEAPONS[int(key) - 1])
    elif key == "q":
        set_weapon(WEAPONS[(WEAPONS.index(current_weapon) + 1) % len(WEAPONS)])
    elif key == "r":
        # R = reload if weapon has ammo system, else locate nearest target
        if current_weapon in ammo and ammo[current_weapon] < MAX_AMMO[current_weapon]:
            _start_reload()
        else:
            locate_target()
    elif key == "escape":
        application.quit()


def end_level(reason):
    """Begin the transition out of the current level, banking its score."""
    global transitioning, transition_timer, total_points, won
    transitioning = True
    transition_timer = 4.0
    total_points += points
    screen_fade(1.0, duration=0.8)
    status_text.color = color.lime
    line = f"{reason}\nLevel score: {points}    Total: {total_points}"
    if level_index < len(LEVELS) - 1:
        status_text.text = line + "\nChoose your upgrade..."
        invoke(show_upgrades, delay=1.2)
    else:
        won = True
        status_text.text = f"VICTORY!  All levels complete\nFinal score: {total_points}"


def update():
    global attack_cd, fx_t, respawn_timer, health, intro_timer, level_timer
    global transitioning, transition_timer, level_index, won
    global cam_shake, bob_t, _last_timer_sec
    global combo, combo_timer, stamina, stamina_exhausted, stamina_regen_lock
    global reloading, reload_timer, reload_weapon, boss_spawned

    attack_cd = max(0.0, attack_cd - time.dt)
    fx_t += time.dt

    # --- combo decay ---
    if combo > 0:
        combo_timer -= time.dt
        if combo_timer <= 0:
            combo = 0
            combo_text.text = ""

    # --- reload timer ---
    if reloading:
        reload_timer -= time.dt
        if reload_timer <= 0:
            ammo[reload_weapon] = MAX_AMMO[reload_weapon]
            reloading = False
            reload_weapon = None
            popup("Reloaded!", color.cyan)
            refresh_hud()

    # --- stamina ---
    sprinting = (held_keys.get("shift", False) and
                 (held_keys['w'] or held_keys['s'] or held_keys['a'] or held_keys['d'])
                 and not player_dead and not stamina_exhausted)
    if sprinting:
        stamina = max(0.0, stamina - time.dt * 25.0)
        player.speed = 10.5 + speed_bonus
        if stamina == 0.0:
            stamina_exhausted = True
            stamina_regen_lock = 1.5
            player.speed = 7.0 + speed_bonus
    else:
        if stamina_exhausted:
            stamina_regen_lock = max(0.0, stamina_regen_lock - time.dt)
            if stamina > 20.0:
                stamina_exhausted = False
        stamina = min(STAMINA_MAX, stamina + time.dt * 12.0)
        if not sprinting:
            player.speed = 7.0 + speed_bonus
    stamina_fg.scale_x = 0.32 * (stamina / STAMINA_MAX)
    stamina_fg.color = (color.hsv(210, 0.8, 0.9) if not stamina_exhausted
                        else color.hsv(0, 0, 0.45))

    # --- camera shake: decay roll each frame; FPC doesn't touch rotation_z ---
    camera.rotation_z = camera.rotation_z * max(0.0, 1.0 - time.dt * 16)
    if cam_shake > 0:
        cam_shake = max(0.0, cam_shake - time.dt * 11)
        camera.rotation_x += random.uniform(-1, 1) * cam_shake * 3.5
        camera.rotation_z += random.uniform(-1, 1) * cam_shake * 2.5

    # --- camera bob while walking (rotation_x add is one-frame; FPC resets base) ---
    if not player_dead and not transitioning:
        walking = held_keys['w'] or held_keys['s'] or held_keys['a'] or held_keys['d']
        if walking:
            bob_t += time.dt * 9.0
            camera.rotation_x += math.sin(bob_t) * 0.28
        else:
            bob_t *= 0.88

    for ent, base_y, ph in water_planes:
        ent.texture_offset = (math.sin(fx_t * 0.3 + ph) * 0.05, fx_t * 0.04)
        ent.y = base_y + math.sin(fx_t * 1.5 + ph) * 0.02
    for wf in waterfall_fx:
        wf.texture_offset = (0, (-fx_t * 1.8) % 1)
    if lava_mesh is not None and lava_mesh.model is not None:
        lava_mesh.color = color.hsv(18, 0.85, 0.85 + 0.15 * math.sin(fx_t * 4))
        lava_mesh.texture_offset = (0, (-fx_t * 0.5) % 1)

    if transitioning:
        transition_timer -= time.dt
        if transition_timer <= 0 and not won and not upgrade_pending:
            if level_index < len(LEVELS) - 1:
                level_index += 1
                build_level(level_index)
                transitioning = False
        return

    if player_dead:
        respawn_timer -= time.dt
        if respawn_timer <= 0:
            respawn()
        return

    if intro_timer > 0:
        intro_timer -= time.dt
        if intro_timer <= 0:
            status_text.text = ""

    # countdown to the 2-minute auto-advance
    level_timer = max(0.0, level_timer - time.dt)   # Bug 6: never go negative

    # Bug 1: rebuild text only when the displayed second changes; update HP bar every frame
    global _last_timer_sec
    _sec = int(level_timer)
    if _sec != _last_timer_sec:
        _last_timer_sec = _sec
        refresh_hud()
    frac = max(0.0, health) / 100.0
    hp_fg.scale_x = 0.32 * frac
    hp_fg.color = color.lime if frac > 0.5 else (color.orange if frac > 0.25 else color.red)

    if player.y < -8:
        respawn(); return

    cell = (round(player.x), round(player.z))
    if cell in lava_cells and abs(player.y - lava_height.get(cell, 0)) < 1.6:
        damage_player(35 * time.dt)

    if health < max_hp:
        health = min(max_hp, health + time.dt * 2.0)

    # Boss spawn: when all sheep and all-but-last hunter are dead
    if (not boss_spawned and sheep_left() == 0 and
            hunters_left() == 1 and total_hunters >= 3):
        boss_spawned = True
        x, z = random_open()
        bh = BossHunter(position=(x, 0, z))
        hunter_list.append(bh)

    # --- shrinking zone (last 20 seconds) ---
    if level_timer <= 20 and level_timer > 0:
        zone_frac = level_timer / 20.0          # 1.0 → 0.0 as time runs out
        safe_r = max(4.0, min(WIDTH, HEIGHT) * 0.4 * zone_frac)
        cx, cz = WIDTH / 2, HEIGHT / 2
        dx, dz = player.x - cx, player.z - cz
        dist_from_center = math.sqrt(dx * dx + dz * dz)
        if dist_from_center > safe_r:
            overshoot = dist_from_center - safe_r
            damage_player(overshoot * 5 * time.dt)
        # pulse the vignette red
        zone_alpha = 0.18 * (1.0 - zone_frac) * (0.6 + 0.4 * math.sin(fx_t * 6))
        damage_overlay.alpha = max(damage_overlay.alpha, zone_alpha)

    # advance when everything is dead, or when the 2-minute timer runs out
    if sheep_left() == 0 and hunters_left() == 0:
        end_level(f"LEVEL {level_index + 1} CLEARED!")
    elif level_timer <= 0:
        end_level(f"LEVEL {level_index + 1} - TIME UP!")


build_level(0)

if __name__ == "__main__":
    app.run()
